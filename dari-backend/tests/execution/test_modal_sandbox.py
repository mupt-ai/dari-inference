from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace
import tarfile

import pytest

from agent_host.domain import ExecutionBackendProvider
from agent_host.execution.managed_keys import ManagedKeyConfig
from agent_host.execution.runtime.prepared import (
    PreparedRuntimeBuildFailure,
    PreparedRuntimeBuildPlatformError,
    PreparedRuntimeBuildRequest,
    PreparedRuntimeBuildResult,
    PreparedRuntimeBuilderRegistry,
    PreparedRuntimeCleanupRequest,
)
from agent_host.execution.sandboxes.backends import (
    PreparedRuntimeDescriptor,
    ResolvedSandboxCredentials,
    SessionSandboxProvisionRequest,
)
from agent_host.execution.sandboxes.modal import prepared_runtime as modal_prepared
from agent_host.execution.sandboxes.modal import sandbox as modal_sandbox
from agent_host.execution.sandboxes.modal import session_backend as modal_session
from agent_host.execution.sandboxes.modal.credentials import (
    MODAL_TOKEN_CREDENTIAL_NAME,
    parse_modal_token_credentials,
)
from agent_host.execution.sandboxes.modal.prepared_runtime import (
    ModalPreparedRuntimeBuilder,
)
from agent_host.execution.sandboxes.modal.sandbox import ModalRuntimeSandbox
from agent_host.execution.sandboxes.modal.session_backend import (
    ModalSessionSandboxBackend,
)


def test_parse_modal_token_credentials_accepts_colon_value() -> None:
    credentials = parse_modal_token_credentials("ak-token:as-secret")

    assert credentials.token_id == "ak-token"
    assert credentials.token_secret == "as-secret"


def test_parse_modal_token_credentials_accepts_json_value() -> None:
    credentials = parse_modal_token_credentials(
        '{"token_id":"ak-token","token_secret":"as-secret"}'
    )

    assert credentials.token_id == "ak-token"
    assert credentials.token_secret == "as-secret"


def test_parse_modal_token_credentials_accepts_key_value_lines() -> None:
    credentials = parse_modal_token_credentials(
        'token_id="ak-token"\ntoken_secret="as-secret"\n'
    )

    assert credentials.token_id == "ak-token"
    assert credentials.token_secret == "as-secret"


def test_parse_modal_token_credentials_rejects_invalid_values() -> None:
    with pytest.raises(ValueError, match="Modal credential value"):
        parse_modal_token_credentials("not-a-token-pair")


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("", "must not be empty"),
        ("{bad-json", "JSON was invalid"),
        ('["not-object"]', "Modal credential value"),
        ('{"token_id":"ak-token"}', "token_secret"),
        ("token_id=ak-token\ntoken_secret", "Modal credential value"),
    ],
)
def test_parse_modal_token_credentials_rejects_malformed_values(
    value: str,
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        parse_modal_token_credentials(value)


def test_managed_key_config_uses_modal_token() -> None:
    config = ManagedKeyConfig(modal_token=" ak-token:as-secret ")

    assert config.managed_key_for(MODAL_TOKEN_CREDENTIAL_NAME) == "ak-token:as-secret"


def test_modal_outbound_cidr_allowlist_follows_internet_access() -> None:
    assert modal_sandbox._outbound_cidr_allowlist(False) == []
    assert modal_sandbox._outbound_cidr_allowlist(True) is None


class _FakeBuilder:
    def __init__(self) -> None:
        self.requests = []

    async def build_prepared_runtime(self, request):  # noqa: ANN001
        self.requests.append(request)
        return PreparedRuntimeBuildResult(
            provider=request.provider,
            prepared_ref="prepared-ref",
            metadata_json={"template_id": "image-id"},
        )

    async def delete_prepared_runtime(self, request) -> None:  # noqa: ANN001
        self.requests.append(request)


@pytest.mark.asyncio
async def test_prepared_runtime_registry_dispatches_modal_provider() -> None:
    modal_builder = _FakeBuilder()
    registry = PreparedRuntimeBuilderRegistry(
        {ExecutionBackendProvider.MODAL: modal_builder}
    )
    request = PreparedRuntimeBuildRequest(
        version_id="ver_123",
        source_archive_bytes=b"archive",
        dockerfile_path=None,
        provider=ExecutionBackendProvider.MODAL,
        provider_api_key="ak-token:as-secret",
    )

    result = await registry.build_prepared_runtime(request)

    assert result.provider is ExecutionBackendProvider.MODAL
    assert modal_builder.requests == [request]


class _FakeStream:
    def __init__(self, value: str) -> None:
        self.value = value

    def read(self) -> str:
        return self.value


class _FakeStdin:
    def __init__(self) -> None:
        self.writes: list[str] = []
        self.closed = False

    def write(self, data: str) -> None:
        self.writes.append(data)

    def write_eof(self) -> None:
        self.closed = True

    def drain(self) -> None:
        return None


class _FakeProcess:
    def __init__(self, *, exit_code: int = 0) -> None:
        self.stdin = _FakeStdin()
        self.stdout = _FakeStream("stdout")
        self.stderr = _FakeStream("stderr")
        self._exit_code = exit_code

    def wait(self) -> int:
        return self._exit_code


class _FakeFilesystem:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.directories: set[str] = set()

    def stat(self, path: str) -> object:
        if path not in self.files and path not in self.directories:
            raise modal_sandbox.SandboxFilesystemNotFoundError("missing")
        return object()

    def make_directory(self, path: str, *, create_parents: bool) -> None:
        assert create_parents is True
        self.directories.add(path)

    def read_bytes(self, path: str) -> bytes:
        return self.files[path]

    def write_text(self, data: str, path: str) -> None:
        self.files[path] = data.encode("utf-8")

    def write_bytes(self, data: bytes, path: str) -> None:
        self.files[path] = data


class _FakeModalSandbox:
    def __init__(self) -> None:
        self.object_id = "sb-123"
        self.filesystem = _FakeFilesystem()
        self.terminated = False
        self.exec_calls: list[dict[str, object]] = []

    def exec(self, *command: str, **kwargs: object) -> _FakeProcess:
        self.exec_calls.append({"command": command, **kwargs})
        return _FakeProcess()

    def tunnels(self) -> dict[int, object]:
        return {8765: SimpleNamespace(url="https://modal-host.example")}

    def snapshot_filesystem(self) -> object:
        return SimpleNamespace(object_id="img-snapshot")

    def terminate(self, *, wait: bool) -> None:
        assert wait is True
        self.terminated = True


@pytest.mark.asyncio
async def test_modal_runtime_sandbox_file_command_tunnel_and_pause() -> None:
    fake = _FakeModalSandbox()
    sandbox = ModalRuntimeSandbox(fake, internet_access=True)

    result = await sandbox.run_command(
        command=("sh", "-c", "cat"),
        envs={"A": "B"},
        timeout_seconds=3,
        stdin_text="input",
    )
    assert result.exit_code == 0
    assert result.stdout == "stdout"
    assert fake.exec_calls[0]["workdir"] == "/workspace"

    assert await sandbox.path_exists("/workspace/missing") is False
    assert await sandbox.make_dir("/workspace") is True
    await sandbox.write_file("/workspace/a.txt", "hello")
    assert await sandbox.path_exists("/workspace/a.txt") is True
    assert await sandbox.read_file("/workspace/a.txt") == b"hello"
    assert sandbox.get_host(8765) == "modal-host.example"

    await sandbox.pause()
    assert sandbox.snapshot_image_id == "img-snapshot"
    assert sandbox.internet_access is True
    assert fake.terminated is True


@pytest.mark.asyncio
async def test_modal_runtime_sandbox_timeout_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeModalSandbox()

    def raise_timeout(*args: object, **kwargs: object) -> object:
        raise modal_sandbox.ExecTimeoutError("timeout")

    fake.exec = raise_timeout  # type: ignore[method-assign]
    sandbox = ModalRuntimeSandbox(fake)

    result = await sandbox.run_command(
        command=("sleep", "10"), envs={}, timeout_seconds=1
    )

    assert result.exit_code == 124
    assert result.error is not None


@pytest.mark.asyncio
async def test_modal_runtime_sandbox_edge_paths() -> None:
    fake = _FakeModalSandbox()
    sandbox = ModalRuntimeSandbox(fake)

    fake.exec = lambda *args, **kwargs: _FakeProcess(exit_code=-1)  # type: ignore[method-assign]
    result = await sandbox.run_command(
        command=("sleep", "10"), envs={}, timeout_seconds=2
    )
    assert result.exit_code == 124
    assert result.error == "Command timed out after 2 seconds."

    await sandbox.write_file("relative.bin", b"bytes")
    assert fake.filesystem.files["relative.bin"] == b"bytes"

    assert sandbox.get_host(8765) == "modal-host.example"
    fake.tunnels = lambda: {}  # type: ignore[method-assign]
    assert sandbox.get_host(8765) == "modal-host.example"

    missing_tunnel_sandbox = ModalRuntimeSandbox(_FakeModalSandbox())
    missing_tunnel_sandbox._sandbox.tunnels = lambda: {}  # type: ignore[method-assign,union-attr]
    with pytest.raises(RuntimeError, match="did not expose"):
        missing_tunnel_sandbox.get_host(8765)

    empty_host_sandbox = ModalRuntimeSandbox(_FakeModalSandbox())
    empty_host_sandbox._sandbox.tunnels = lambda: {8765: SimpleNamespace(url="")}  # type: ignore[method-assign,union-attr]
    with pytest.raises(RuntimeError, match="did not include a host"):
        empty_host_sandbox.get_host(8765)

    bad_snapshot_sandbox = ModalRuntimeSandbox(_FakeModalSandbox())
    bad_snapshot_sandbox._sandbox.snapshot_filesystem = lambda: SimpleNamespace(
        object_id=""
    )  # type: ignore[method-assign,union-attr]
    with pytest.raises(RuntimeError, match="snapshot did not return"):
        await bad_snapshot_sandbox.pause()

    await sandbox.close()


class _FakeModalImage:
    def __init__(self, object_id: str = "img-built") -> None:
        self.object_id = object_id

    def build(self, app: object) -> "_FakeModalImage":
        assert app == "app"
        return self


def _archive_with_dockerfile() -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        dockerfile = b"FROM debian:bookworm-slim\n"
        info = tarfile.TarInfo("Dockerfile")
        info.size = len(dockerfile)
        archive.addfile(info, io.BytesIO(dockerfile))
    return buffer.getvalue()


def test_modal_runtime_sandbox_provider_create_and_connect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: dict[str, object] = {}
    monkeypatch.setattr(
        modal_sandbox.modal.Client,
        "from_credentials",
        lambda token_id, token_secret: (token_id, token_secret),
    )
    monkeypatch.setattr(
        modal_sandbox.modal.App,
        "lookup",
        lambda name, create_if_missing, client: calls.setdefault("app", "app"),
    )
    monkeypatch.setattr(
        modal_sandbox.modal.Image,
        "from_id",
        lambda image_id, client: calls.setdefault("image_id", image_id),
    )

    def fake_create(*args: str, **kwargs: object) -> _FakeModalSandbox:
        calls["entrypoint"] = args
        calls["create_kwargs"] = kwargs
        return _FakeModalSandbox()

    monkeypatch.setattr(modal_sandbox.modal.Sandbox, "create", fake_create)
    provider = modal_sandbox.ModalRuntimeSandboxProvider(
        image_id="img-prepared",
        api_key="ak-token:as-secret",
        cpu_count=2,
        memory_mb=1024,
    )

    sandbox = provider._create_sandbox_sync(
        {"A": "B"}, {"tag": "value"}, 60, internet_access=False
    )

    assert sandbox.backend_name == "modal"
    kwargs = calls["create_kwargs"]
    assert isinstance(kwargs, dict)
    assert kwargs["outbound_cidr_allowlist"] == []
    assert kwargs["cpu"] == (2.0, 2.0)
    assert kwargs["memory"] == (1024, 1024)

    monkeypatch.setattr(
        modal_sandbox.modal.Sandbox,
        "from_id",
        lambda sandbox_id, client: _FakeModalSandbox(),
    )
    connected = provider._connect_sandbox_sync("sb-123", internet_access=True)
    assert connected.backend_name == "modal"
    assert isinstance(connected, ModalRuntimeSandbox)
    assert connected.internet_access is True
    assert connected.cpu_count == 2
    assert connected.memory_mb == 1024


@pytest.mark.asyncio
async def test_modal_runtime_sandbox_provider_async_methods_delegate() -> None:
    provider = modal_sandbox.ModalRuntimeSandboxProvider(
        image_id="img-prepared",
        api_key="ak-token:as-secret",
    )
    fake = _FakeModalSandbox()
    provider._create_sandbox_sync = lambda *args, **kwargs: ModalRuntimeSandbox(fake)  # type: ignore[method-assign]
    provider._connect_sandbox_sync = lambda sandbox_id, internet_access=False: (
        ModalRuntimeSandbox(fake, internet_access=internet_access)
    )  # type: ignore[method-assign]

    created = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=2,
        envs={},
        metadata={},
        timeout_seconds=60,
    )
    resumed = await provider.create_sandbox_from_image(
        image_id="img-snapshot",
        envs={},
        tags={},
        timeout_seconds=60,
    )
    connected = await provider.connect_sandbox(sandbox_id="sb-123", timeout_seconds=60)

    assert created.backend_name == "modal"
    assert resumed.backend_name == "modal"
    assert connected.backend_name == "modal"


def test_modal_runtime_sandbox_provider_requires_image_and_maps_not_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        modal_sandbox.modal.Client,
        "from_credentials",
        lambda token_id, token_secret: (token_id, token_secret),
    )
    monkeypatch.setattr(
        modal_sandbox.modal.App,
        "lookup",
        lambda name, create_if_missing, client: "app",
    )
    provider = modal_sandbox.ModalRuntimeSandboxProvider(api_key="ak-token:as-secret")

    with pytest.raises(RuntimeError, match="requires a prepared runtime image"):
        provider._create_sandbox_sync({}, {}, 60)

    def raise_not_found(*args: object, **kwargs: object) -> object:
        raise modal_sandbox.NotFoundError("missing")

    monkeypatch.setattr(modal_sandbox.modal.Sandbox, "from_id", raise_not_found)
    with pytest.raises(RuntimeError, match="was not found"):
        provider._connect_sandbox_sync("sb-missing")


@pytest.mark.asyncio
async def test_modal_prepared_runtime_builder_builds_result_and_deletes_noop() -> None:
    builder = ModalPreparedRuntimeBuilder()
    builder._build_image_from_archive_sync = lambda request: "img-built"  # type: ignore[method-assign]

    result = await builder.build_prepared_runtime(
        PreparedRuntimeBuildRequest(
            version_id="ver_123",
            source_archive_bytes=b"archive",
            dockerfile_path="Dockerfile",
            provider=ExecutionBackendProvider.MODAL,
            provider_api_key="ak-token:as-secret",
        )
    )
    await builder.delete_prepared_runtime(
        PreparedRuntimeCleanupRequest(
            provider=ExecutionBackendProvider.MODAL,
            prepared_ref="prepared-modal-ver_123",
            provider_api_key="ak-token:as-secret",
            metadata_json={},
        )
    )

    assert result.provider is ExecutionBackendProvider.MODAL
    assert result.metadata_json == {"template_id": "img-built", "image_id": "img-built"}


@pytest.mark.asyncio
async def test_modal_prepared_runtime_builder_rejects_empty_provider_key() -> None:
    with pytest.raises(PreparedRuntimeBuildPlatformError, match="provider_api_key"):
        await ModalPreparedRuntimeBuilder().build_prepared_runtime(
            PreparedRuntimeBuildRequest(
                version_id="ver_123",
                source_archive_bytes=b"archive",
                dockerfile_path="Dockerfile",
                provider=ExecutionBackendProvider.MODAL,
                provider_api_key=" ",
            )
        )


def test_modal_prepared_runtime_builder_prepares_dockerfiles(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    builder = ModalPreparedRuntimeBuilder()
    monkeypatch.setattr(
        modal_prepared,
        "_write_managed_base_dockerfile",
        lambda **kwargs: tmp_path / "Dockerfile.managed",
    )
    monkeypatch.setattr(
        modal_prepared,
        "_write_augmented_dockerfile",
        lambda **kwargs: "Dockerfile.augmented",
    )

    base_request = PreparedRuntimeBuildRequest(
        version_id="ver_123",
        source_archive_bytes=b"archive",
        dockerfile_path=None,
        provider=ExecutionBackendProvider.MODAL,
        provider_api_key="ak-token:as-secret",
    )
    assert builder._prepare_dockerfile(base_request, tmp_path) == "Dockerfile.managed"

    augmented_request = PreparedRuntimeBuildRequest(
        version_id="ver_123",
        source_archive_bytes=b"archive",
        dockerfile_path="Dockerfile",
        provider=ExecutionBackendProvider.MODAL,
        provider_api_key="ak-token:as-secret",
        install_pi_runtime=True,
    )
    assert (
        builder._prepare_dockerfile(augmented_request, tmp_path)
        == "Dockerfile.augmented"
    )

    plain_request = PreparedRuntimeBuildRequest(
        version_id="ver_123",
        source_archive_bytes=b"archive",
        dockerfile_path="Dockerfile",
        provider=ExecutionBackendProvider.MODAL,
        provider_api_key="ak-token:as-secret",
    )
    assert builder._prepare_dockerfile(plain_request, tmp_path) == "Dockerfile"

    conflict_request = PreparedRuntimeBuildRequest(
        version_id="ver_123",
        source_archive_bytes=b"archive",
        dockerfile_path="Dockerfile",
        provider=ExecutionBackendProvider.MODAL,
        provider_api_key="ak-token:as-secret",
        apt_packages=("git",),
    )
    with pytest.raises(PreparedRuntimeBuildFailure, match="cannot be combined"):
        builder._prepare_dockerfile(conflict_request, tmp_path)


def test_modal_prepared_runtime_builder_normalizes_exceptions() -> None:
    assert isinstance(
        modal_prepared._normalize_build_exception(
            PreparedRuntimeBuildFailure("bad Dockerfile")
        ),
        PreparedRuntimeBuildFailure,
    )
    assert isinstance(
        modal_prepared._normalize_build_exception(ValueError("bad credentials")),
        PreparedRuntimeBuildFailure,
    )
    assert isinstance(
        modal_prepared._normalize_build_exception(RuntimeError("platform down")),
        PreparedRuntimeBuildPlatformError,
    )


@pytest.mark.asyncio
async def test_modal_prepared_runtime_builder_reraises_normalized_exception() -> None:
    builder = ModalPreparedRuntimeBuilder()
    expected = PreparedRuntimeBuildFailure("bad Dockerfile")

    def raise_expected(request: object) -> str:
        del request
        raise expected

    builder._build_image_from_archive_sync = raise_expected  # type: ignore[method-assign]

    with pytest.raises(PreparedRuntimeBuildFailure) as exc_info:
        await builder.build_prepared_runtime(
            PreparedRuntimeBuildRequest(
                version_id="ver_123",
                source_archive_bytes=b"archive",
                dockerfile_path="Dockerfile",
                provider=ExecutionBackendProvider.MODAL,
                provider_api_key="ak-token:as-secret",
            )
        )

    assert exc_info.value is expected
    assert exc_info.value.__cause__ is None


def test_modal_prepared_runtime_builder_builds_image(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: dict[str, object] = {}
    monkeypatch.setattr(
        modal_prepared.modal.Client,
        "from_credentials",
        lambda token_id, token_secret: (token_id, token_secret),
    )
    monkeypatch.setattr(
        modal_prepared.modal.App,
        "lookup",
        lambda name, create_if_missing, client: calls.setdefault("app", "app"),
    )

    def fake_from_dockerfile(path: str, **kwargs: object) -> _FakeModalImage:
        calls["dockerfile"] = Path(path).name
        calls["context_dir"] = kwargs["context_dir"]
        return _FakeModalImage()

    monkeypatch.setattr(
        modal_prepared.modal.Image,
        "from_dockerfile",
        fake_from_dockerfile,
    )
    request = PreparedRuntimeBuildRequest(
        version_id="ver_modal_unit",
        source_archive_bytes=_archive_with_dockerfile(),
        dockerfile_path="Dockerfile",
        provider=ExecutionBackendProvider.MODAL,
        provider_api_key="ak-token:as-secret",
    )

    result = ModalPreparedRuntimeBuilder()._build_image_from_archive_sync(request)

    assert result == "img-built"
    assert calls["dockerfile"] == "Dockerfile"


@pytest.mark.asyncio
async def test_modal_prepared_runtime_builder_rejects_wrong_provider() -> None:
    with pytest.raises(PreparedRuntimeBuildFailure):
        await ModalPreparedRuntimeBuilder().build_prepared_runtime(
            PreparedRuntimeBuildRequest(
                version_id="ver_123",
                source_archive_bytes=b"archive",
                dockerfile_path=None,
                provider=ExecutionBackendProvider.E2B,
                provider_api_key="ak-token:as-secret",
            )
        )


class _FakeProvider:
    init_kwargs: list[dict[str, object]] = []
    provision_requests: list[dict[str, object]] = []
    resumed: list[dict[str, object]] = []

    def __init__(self, **kwargs: object) -> None:
        self.kwargs = kwargs
        self.init_kwargs.append(kwargs)

    async def create_sandbox(self, **kwargs: object) -> ModalRuntimeSandbox:
        self.provision_requests.append(kwargs)
        return ModalRuntimeSandbox(_FakeModalSandbox())

    async def connect_sandbox(self, **kwargs: object) -> ModalRuntimeSandbox:
        self.resumed.append(kwargs)
        return ModalRuntimeSandbox(_FakeModalSandbox())

    async def create_sandbox_from_image(self, **kwargs: object) -> ModalRuntimeSandbox:
        self.resumed.append(kwargs)
        return ModalRuntimeSandbox(_FakeModalSandbox(), internet_access=True)


@pytest.mark.asyncio
async def test_modal_session_backend_provision_connect_and_handle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _FakeProvider.init_kwargs.clear()
    _FakeProvider.provision_requests.clear()
    _FakeProvider.resumed.clear()
    monkeypatch.setattr(modal_session, "ModalRuntimeSandboxProvider", _FakeProvider)
    backend = ModalSessionSandboxBackend()
    credentials = ResolvedSandboxCredentials(
        provider=ExecutionBackendProvider.MODAL,
        api_key="ak-token:as-secret",
    )

    sandbox = await backend.provision_sandbox(
        SessionSandboxProvisionRequest(
            session_id="sess_123",
            message_id="msg_123",
            attempt=1,
            runtime_environment={},
            credentials=credentials,
            prepared_runtime=PreparedRuntimeDescriptor(
                provider=ExecutionBackendProvider.MODAL,
                template_id="img-prepared",
            ),
            timeout_seconds=60,
            metadata={},
            cpu_count=2,
            memory_mb=1024,
        )
    )
    assert sandbox.backend_name == "modal"
    assert _FakeProvider.init_kwargs[-1]["cpu_count"] == 2
    assert _FakeProvider.init_kwargs[-1]["memory_mb"] == 1024

    resumed = await backend.connect_sandbox(
        credentials=credentials,
        provider_handle_json={
            "sandbox_id": "sb-old",
            "snapshot_image_id": "img-snapshot",
            "internet_access": True,
            "cpu_count": 2,
            "memory_mb": 1024,
        },
        timeout_seconds=60,
        runtime_environment={"OPENAI_API_KEY": "sk-test"},
    )
    assert resumed.backend_name == "modal"
    assert _FakeProvider.resumed[-1]["image_id"] == "img-snapshot"
    assert _FakeProvider.resumed[-1]["envs"] == {"OPENAI_API_KEY": "sk-test"}
    assert _FakeProvider.init_kwargs[-1]["cpu_count"] == 2
    assert _FakeProvider.init_kwargs[-1]["memory_mb"] == 1024
    assert "snapshot_image_id" not in backend.build_provider_handle(resumed)

    reconnected = await backend.connect_sandbox(
        credentials=credentials,
        provider_handle_json={
            "sandbox_id": "sb-old",
            "internet_access": True,
            "cpu_count": 2,
            "memory_mb": 1024,
        },
        timeout_seconds=60,
    )
    assert reconnected.backend_name == "modal"
    assert _FakeProvider.resumed[-1]["sandbox_id"] == "sb-old"
    assert _FakeProvider.resumed[-1]["internet_access"] is True

    with pytest.raises(RuntimeError, match="requires runtime_environment"):
        await backend.connect_sandbox(
            credentials=credentials,
            provider_handle_json={
                "sandbox_id": "sb-old",
                "snapshot_image_id": "img-snapshot",
            },
            timeout_seconds=60,
        )

    modal_runtime = ModalRuntimeSandbox(
        _FakeModalSandbox(), internet_access=True, cpu_count=2, memory_mb=1024
    )
    await modal_runtime.pause()
    handle = backend.build_provider_handle(modal_runtime)
    assert handle["backend_name"] == "modal"
    assert handle["snapshot_image_id"] == "img-snapshot"
    assert handle["internet_access"] is True
    assert handle["cpu_count"] == 2
    assert handle["memory_mb"] == 1024


@pytest.mark.asyncio
async def test_modal_session_backend_rejects_wrong_provider() -> None:
    backend = ModalSessionSandboxBackend()
    with pytest.raises(RuntimeError, match="Unsupported sandbox provider"):
        await backend.provision_sandbox(
            SessionSandboxProvisionRequest(
                session_id="sess_123",
                message_id="msg_123",
                attempt=1,
                runtime_environment={},
                credentials=ResolvedSandboxCredentials(
                    provider=ExecutionBackendProvider.E2B,
                    api_key="e2b-key",
                ),
                prepared_runtime=None,
                timeout_seconds=60,
                metadata={},
            )
        )
