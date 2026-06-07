from __future__ import annotations

import hashlib
import io
import json
import tarfile
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from agent_host.contracts import RuntimeToolExecutionContext
from agent_host.contracts.temporal import PreparedSessionExecution
from agent_host.db import (
    Agent,
    Organization,
    Session,
    SessionSandbox,
    StorageBinding,
    SourceSnapshot,
    User,
    Version,
    metadata,
)
from agent_host.domain import (
    ArchiveFormat,
    ExecutionBackendProvider,
    SessionSandboxStatus,
    SessionStatus,
    SourceSnapshotOrigin,
    SourceSnapshotStatus,
    StorageBindingProvider,
    StorageProvider,
)
from agent_host.execution import (
    InMemoryObjectStore,
    LocalSessionSandboxBackend,
    ResolvedSandboxCredentials,
    SandboxCommandResult,
    SessionSandboxBackendRegistry,
    SessionSandboxManager,
)
import agent_host.execution.sandboxes.sessions as session_sandboxes
import agent_host.execution.sandboxes.e2b.session_backend as e2b_session_backend_module
from agent_host.execution.sandboxes.e2b.session_backend import (
    E2BSessionSandboxBackend,
    _resolve_e2b_launch_ref,
)
from agent_host.execution.sandboxes import (
    PreparedRuntimeDescriptor,
    SessionSandboxProvisionRequest,
)
from agent_host.execution.sandboxes.sessions import (
    _build_gcsfuse_mount_script,
    _manifest_storage_mount_path,
    _storage_mount_target,
)


class ArchivePathRecordingSandbox:
    sandbox_id = "sandbox_123"
    backend_name = "test"
    bundle_root = "/bundle"
    workspace_root = "/workspace"

    def __init__(self) -> None:
        self.directories: list[str] = []
        self.commands: list[str] = []
        self.writes: dict[str, bytes | str] = {}

    async def run_command(self, *, command, envs, timeout_seconds, stdin_text=None):
        del envs, timeout_seconds, stdin_text
        command_text = str(command[-1])
        self.commands.append(command_text)
        if "/workspace/.dari/source-bundle.tar.gz" in command_text:
            return SandboxCommandResult(
                exit_code=1,
                stdout="",
                stderr=(
                    "rm: cannot remove '/workspace/.dari/source-bundle.tar.gz': "
                    "Permission denied"
                ),
            )
        return SandboxCommandResult(exit_code=0, stdout="", stderr="")

    async def path_exists(self, path: str) -> bool:
        return path in self.writes

    async def make_dir(self, path: str) -> bool:
        self.directories.append(path)
        return True

    async def read_file(self, path: str) -> bytes:
        value = self.writes[path]
        if isinstance(value, str):
            return value.encode("utf-8")
        return value

    async def write_file(self, path: str, data: bytes | str) -> None:
        self.writes[path] = data

    def get_host(self, port: int) -> str:
        return f"localhost:{port}"

    async def pause(self) -> None:
        return None

    async def close(self) -> None:
        return None


class RecordingRuntimeSandbox(ArchivePathRecordingSandbox):
    def __init__(
        self,
        *,
        run_results: list[SandboxCommandResult | None] | None = None,
    ) -> None:
        super().__init__()
        self.run_results = list(run_results or [])
        self.closed = False
        self.paused = False

    async def run_command(self, *, command, envs, timeout_seconds, stdin_text=None):
        del envs, timeout_seconds, stdin_text
        self.commands.append(str(command[-1]))
        if self.run_results:
            return self.run_results.pop(0)
        return SandboxCommandResult(exit_code=0, stdout="", stderr="")

    async def pause(self) -> None:
        self.paused = True

    async def close(self) -> None:
        self.closed = True


class RecordingSessionBackend:
    def __init__(
        self,
        sandbox: RecordingRuntimeSandbox | None = None,
        *,
        connect_result: RecordingRuntimeSandbox | None = None,
        connect_raises: bool = False,
    ) -> None:
        self.sandbox = sandbox or RecordingRuntimeSandbox()
        self.connect_result = connect_result
        self.connect_raises = connect_raises
        self.provision_requests: list[SessionSandboxProvisionRequest] = []
        self.connect_requests: list[dict[str, object]] = []

    async def provision_sandbox(self, request: SessionSandboxProvisionRequest):
        self.provision_requests.append(request)
        return self.sandbox

    async def connect_sandbox(
        self,
        *,
        credentials: ResolvedSandboxCredentials,
        provider_handle_json: dict[str, object],
        timeout_seconds: int,
        runtime_environment: dict[str, str] | None = None,
    ):
        self.connect_requests.append(
            {
                "credentials": credentials,
                "provider_handle_json": provider_handle_json,
                "timeout_seconds": timeout_seconds,
                "runtime_environment": runtime_environment,
            }
        )
        if self.connect_raises:
            raise RuntimeError("connect failed")
        return self.connect_result

    def build_provider_handle(self, sandbox) -> dict[str, object]:
        return {
            "sandbox_id": sandbox.sandbox_id,
            "backend_name": sandbox.backend_name,
        }


class FakeOrganizationCredentialResolver:
    def __init__(
        self,
        values: dict[str, str] | None = None,
        *,
        managed_names: set[str] | None = None,
    ) -> None:
        self._values = {} if values is None else dict(values)
        self._managed_names: set[str] = set(managed_names or set())
        self.calls: list[tuple[str, str, bool]] = []

    async def resolve_one(
        self,
        organization_id: str,
        name: str,
        *,
        touch_last_used: bool = True,
    ) -> SimpleNamespace:
        self.calls.append((organization_id, name, touch_last_used))
        return SimpleNamespace(
            value=self._values[name],
            managed=name in self._managed_names,
        )

    def managed_key_for(self, name: str) -> str | None:
        if name not in self._managed_names:
            return None
        return self._values.get(name)


def _build_bundle_archive_bytes(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, contents in files.items():
            info = tarfile.TarInfo(name=name)
            info.size = len(contents)
            archive.addfile(info, io.BytesIO(contents))
    return buffer.getvalue()


@pytest.mark.asyncio
async def test_materialize_source_bundle_uses_temp_archive_outside_workspace() -> None:
    object_store = InMemoryObjectStore()
    await object_store.write_object(
        bucket="source-bucket",
        object_key="source-snapshots/src_123/source.tar.gz",
        content_type="application/gzip",
        payload=_build_bundle_archive_bytes({"dari.yml": b"name: support-agent\n"}),
    )
    manager = SessionSandboxManager(
        session_factory=object(),
        object_store=object_store,
        source_snapshot_bucket="source-bucket",
        credential_resolver=object(),
        backend_registry=SessionSandboxBackendRegistry({}),
    )
    sandbox = ArchivePathRecordingSandbox()

    await manager._materialize_source_bundle(
        sandbox=sandbox,
        source_bundle_bucket="source-bucket",
        source_bundle_key="source-snapshots/src_123/source.tar.gz",
    )

    assert "/tmp/dari-agent-host-source-bundle/source-bundle.tar.gz" in sandbox.writes
    assert all(not path.startswith("/workspace/") for path in sandbox.writes)
    assert all(
        "/workspace/.dari/source-bundle.tar.gz" not in command
        for command in sandbox.commands
    )


@pytest.mark.asyncio
async def test_materialize_source_bundle_rechecks_verified_checksum() -> None:
    archive_bytes = _build_bundle_archive_bytes({"dari.yml": b"name: support-agent\n"})
    tampered = archive_bytes[:-1] + (b"0" if archive_bytes[-1:] != b"0" else b"1")
    object_store = InMemoryObjectStore()
    await object_store.write_object(
        bucket="source-bucket",
        object_key="source-snapshots/src_123/source.tar.gz",
        content_type="application/gzip",
        payload=tampered,
    )
    manager = SessionSandboxManager(
        session_factory=object(),
        object_store=object_store,
        source_snapshot_bucket="source-bucket",
        credential_resolver=object(),
        backend_registry=SessionSandboxBackendRegistry({}),
    )

    with pytest.raises(RuntimeError, match="checksum"):
        await manager._materialize_source_bundle(
            sandbox=ArchivePathRecordingSandbox(),
            source_bundle_bucket="source-bucket",
            source_bundle_key="source-snapshots/src_123/source.tar.gz",
            source_bundle_sha256=hashlib.sha256(archive_bytes).hexdigest(),
            source_bundle_size_bytes=len(archive_bytes),
        )


def _build_stored_manifest_json(
    *,
    sandbox: dict[str, object],
) -> dict[str, object]:
    sandbox_with_dockerfile = dict(sandbox)
    sandbox_with_dockerfile.setdefault("dockerfile", "Dockerfile")
    return {
        "name": "support-agent",
        "harness": "pi",
        "instructions": {"system": "prompts/system.md"},
        "llm": {"model": "openai/gpt-5.5"},
        "sandbox": sandbox_with_dockerfile,
        "built_in_tools": [],
        "custom_tools": [],
    }


def _version_record(
    *,
    manifest_json: dict[str, object] | None = None,
    runtime_metadata_json: dict[str, object] | None = None,
) -> Version:
    return Version(
        id="ver_123",
        agent_id="agt_123",
        source_snapshot_id=None,
        manifest_json=manifest_json
        or _build_stored_manifest_json(sandbox={"provider": "e2b"}),
        source_bundle_key="source-snapshots/src_123/source.tar.gz",
        source_metadata=None,
        runtime_metadata_json=runtime_metadata_json,
        created_by_api_key_id=None,
    )


def _session_sandbox_record(
    *,
    session_id: str = "sess_123",
    version_id: str = "ver_123",
    provider_handle_json: dict[str, object] | None = None,
    metadata_json: dict[str, object] | None = None,
) -> SessionSandbox:
    now = datetime.now(tz=UTC)
    return SessionSandbox(
        id="ssbx_123",
        session_id=session_id,
        version_id=version_id,
        provider=ExecutionBackendProvider.E2B,
        status=SessionSandboxStatus.ACTIVE,
        provider_handle_json=provider_handle_json,
        metadata_json=metadata_json or {},
        created_at=now,
        updated_at=now,
        closed_at=None,
    )


def _loaded_context(
    *,
    session_sandbox: SessionSandbox | None = None,
    version: Version | None = None,
    provider_handle_json: dict[str, object] | None = None,
    storage_binding: object | None = None,
    credentials: ResolvedSandboxCredentials | None = None,
    source_bundle_sha256: str | None = None,
    source_bundle_size_bytes: int | None = None,
) -> session_sandboxes._LoadedSessionSandboxContext:
    return session_sandboxes._LoadedSessionSandboxContext(
        organization_id="org_123",
        storage_binding=storage_binding,  # type: ignore[arg-type]
        session_sandbox=session_sandbox,
        version=version or _version_record(),
        internet_access=False,
        credentials=credentials
        or ResolvedSandboxCredentials(
            provider=ExecutionBackendProvider.E2B,
            api_key="sk-test",
            managed=True,
        ),
        prepared_runtime=None,
        provider_handle_json=provider_handle_json,
        source_bundle_sha256=source_bundle_sha256,
        source_bundle_size_bytes=source_bundle_size_bytes,
        source_bundle_bucket="source-bucket",
    )


@pytest.fixture
async def session_factory() -> async_sessionmaker[AsyncSession]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)

    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()


async def _seed_context(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    object_store: InMemoryObjectStore,
    include_prepared_runtime: bool = True,
    manifest_sandbox: dict[str, str] | None = None,
) -> dict[str, str]:
    sandbox_config = manifest_sandbox or {
        "provider": "e2b",
        "provider_api_key_secret": "E2B_API_KEY",
    }
    source_bundle_key = "source-snapshots/src_123/source.tar.gz"
    archive_bytes = _build_bundle_archive_bytes(
        {
            "dari.yml": b"name: support-agent\nharness: pi\n",
            "bundle.txt": b"hello from bundle\n",
        }
    )
    await object_store.write_object(
        bucket="source-bucket",
        object_key=source_bundle_key,
        content_type="application/gzip",
        payload=archive_bytes,
    )
    runtime_metadata_json: dict[str, object] = {
        "agent_host": {
            "execution_backend": "sandbox",
        }
    }
    if include_prepared_runtime:
        runtime_metadata_json["agent_host"] = {
            "execution_backend": "sandbox",
            "manifest_sandbox_prepared_runtime": {
                "provider": "e2b",
                "template_id": "tpl_manifest",
            },
        }

    async with session_factory() as session:
        user = User(
            id="usr_123",
            supabase_user_id="sup_usr_123",
            email="user@example.test",
            display_name="User",
        )
        organization = Organization(
            id="org_123",
            name="Test Org",
            slug="test-org",
            created_by_user_id=user.id,
            personal_owner_user_id=None,
        )
        agent = Agent(
            id="agt_123",
            name="support-agent",
            organization_id=organization.id,
            active_version_id=None,
        )
        source_snapshot = SourceSnapshot(
            id="src_123",
            organization_id=organization.id,
            status=SourceSnapshotStatus.READY,
            storage_provider=StorageProvider.GCS,
            bucket="source-bucket",
            object_key=source_bundle_key,
            archive_format=ArchiveFormat.TAR_GZ,
            size_bytes=len(archive_bytes),
            archive_sha256=hashlib.sha256(archive_bytes).hexdigest(),
            origin=SourceSnapshotOrigin.LOCAL_CLI,
            metadata_json=None,
            created_by_api_key_id=None,
            uploaded_at=datetime.now(tz=UTC),
            verified_at=datetime.now(tz=UTC),
        )
        version = Version(
            id="ver_123",
            agent_id=agent.id,
            source_snapshot_id=source_snapshot.id,
            manifest_json=_build_stored_manifest_json(sandbox=sandbox_config),
            source_bundle_key=source_bundle_key,
            source_metadata=None,
            runtime_metadata_json=runtime_metadata_json,
            created_by_api_key_id=None,
        )
        session_record = Session(
            id="sess_123",
            organization_id=organization.id,
            agent_id=agent.id,
            version_id=version.id,
            storage_binding_id=None,
            status=SessionStatus.IDLE.value,
            last_message_id=None,
            last_message_status=None,
        )
        agent.active_version_id = version.id
        session.add_all(
            [user, organization, agent, source_snapshot, version, session_record]
        )
        await session.commit()

    return {
        "session_id": "sess_123",
        "message_id": "msg_123",
        "version_id": "ver_123",
    }


def test_resolve_e2b_launch_ref_uses_manifest_template_id() -> None:
    descriptor = PreparedRuntimeDescriptor(
        provider=ExecutionBackendProvider.E2B,
        template_id="tpl_manifest",
    )
    assert _resolve_e2b_launch_ref(prepared_runtime=descriptor) == "tpl_manifest"


def test_resolve_e2b_launch_ref_requires_prepared_runtime() -> None:
    with pytest.raises(RuntimeError, match="requires a prepared runtime template"):
        _resolve_e2b_launch_ref(prepared_runtime=None)


@pytest.mark.asyncio
async def test_e2b_session_sandbox_backend_provisions_with_manifest_template(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_calls: list[dict[str, object]] = []

    class FakeProvider:
        def __init__(self, *, template=None, api_key=None, secure=True) -> None:  # noqa: ANN001
            create_calls.append({"template": template, "api_key": api_key})

        async def create_sandbox(
            self,
            *,
            session_id: str,
            message_id: str,
            attempt: int,
            envs: dict[str, str],
            metadata: dict[str, str],
            timeout_seconds: int,
            internet_access: bool = False,
        ) -> SimpleNamespace:
            create_calls[-1]["request"] = {
                "session_id": session_id,
                "message_id": message_id,
                "attempt": attempt,
                "envs": envs,
                "metadata": metadata,
                "timeout_seconds": timeout_seconds,
                "internet_access": internet_access,
            }
            return SimpleNamespace(
                sandbox_id="sbx_123",
                backend_name="e2b",
                bundle_root="/workspace",
                workspace_root="/workspace",
            )

    monkeypatch.setattr(
        e2b_session_backend_module,
        "E2BRuntimeSandboxProvider",
        FakeProvider,
    )

    backend = E2BSessionSandboxBackend()
    sandbox = await backend.provision_sandbox(
        SessionSandboxProvisionRequest(
            session_id="sess_123",
            message_id="msg_123",
            attempt=1,
            runtime_environment={"OPENAI_API_KEY": "sk-test"},
            credentials=ResolvedSandboxCredentials(
                provider=ExecutionBackendProvider.E2B,
                api_key="test-key",
            ),
            prepared_runtime=PreparedRuntimeDescriptor(
                provider=ExecutionBackendProvider.E2B,
                template_id="tpl_manifest",
            ),
            timeout_seconds=300,
            metadata={"version_id": "ver_123"},
            internet_access=True,
        )
    )

    assert sandbox.sandbox_id == "sbx_123"
    assert create_calls == [
        {
            "template": "tpl_manifest",
            "api_key": "test-key",
            "request": {
                "session_id": "sess_123",
                "message_id": "msg_123",
                "attempt": 1,
                "envs": {"OPENAI_API_KEY": "sk-test"},
                "metadata": {"version_id": "ver_123"},
                "timeout_seconds": 300,
                "internet_access": True,
            },
        }
    ]


@pytest.mark.asyncio
async def test_e2b_session_sandbox_backend_rejects_non_e2b_credentials() -> None:
    backend = E2BSessionSandboxBackend()
    with pytest.raises(RuntimeError):
        await backend.provision_sandbox(
            SessionSandboxProvisionRequest(
                session_id="sess_123",
                message_id="msg_123",
                attempt=1,
                runtime_environment={},
                credentials=ResolvedSandboxCredentials(
                    provider=ExecutionBackendProvider.MODAL,
                    api_key="whatever",
                ),
                prepared_runtime=None,
                timeout_seconds=60,
                metadata={},
            )
        )


@pytest.mark.asyncio
async def test_e2b_session_sandbox_backend_connects_existing_handle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider_calls: list[dict[str, object]] = []

    class FakeProvider:
        def __init__(self, *, api_key: str) -> None:
            provider_calls.append({"api_key": api_key})

        async def connect_sandbox(
            self,
            *,
            sandbox_id: str,
            timeout_seconds: int,
        ) -> SimpleNamespace:
            provider_calls[-1]["request"] = {
                "sandbox_id": sandbox_id,
                "timeout_seconds": timeout_seconds,
            }
            return SimpleNamespace(sandbox_id="sbx_connected", backend_name="e2b")

    monkeypatch.setattr(
        e2b_session_backend_module,
        "E2BRuntimeSandboxProvider",
        FakeProvider,
    )

    backend = E2BSessionSandboxBackend()
    sandbox = await backend.connect_sandbox(
        credentials=ResolvedSandboxCredentials(
            provider=ExecutionBackendProvider.E2B,
            api_key="test-key",
        ),
        provider_handle_json={"sandbox_id": "sbx_existing"},
        timeout_seconds=45,
    )

    assert sandbox.sandbox_id == "sbx_connected"
    assert provider_calls == [
        {
            "api_key": "test-key",
            "request": {
                "sandbox_id": "sbx_existing",
                "timeout_seconds": 45,
            },
        }
    ]
    assert backend.build_provider_handle(sandbox) == {
        "sandbox_id": "sbx_connected",
        "backend_name": "e2b",
    }


@pytest.mark.asyncio
async def test_session_sandbox_manager_requires_manifest_sandbox(
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
) -> None:
    object_store = InMemoryObjectStore()
    context = await _seed_context(
        session_factory, object_store=object_store, include_prepared_runtime=False
    )
    # Overwrite the manifest to drop the sandbox block.
    async with session_factory() as session:
        version = await session.get(Version, context["version_id"])
        assert version is not None
        version.manifest_json = {
            "name": "support-agent",
            "harness": "pi",
            "instructions": {"system": "prompts/system.md"},
            "llm": {"model": "openai/gpt-5.5"},
            "runtime": {"dockerfile": "Dockerfile"},
            "built_in_tools": [],
            "custom_tools": [],
        }
        await session.commit()

    credential_resolver = FakeOrganizationCredentialResolver({"E2B_API_KEY": "sk"})
    registry = SessionSandboxBackendRegistry(
        {ExecutionBackendProvider.E2B: LocalSessionSandboxBackend()}
    )
    manager = SessionSandboxManager(
        session_factory,
        object_store=object_store,
        source_snapshot_bucket="source-bucket",
        credential_resolver=credential_resolver,
        backend_registry=registry,
    )

    with pytest.raises((RuntimeError, ValueError)):
        await manager.acquire_for_tool_execution(
            RuntimeToolExecutionContext(
                session_id=context["session_id"],
                message_id=context["message_id"],
                attempt=1,
                version_id=context["version_id"],
            ),
            runtime_environment={},
        )
    del tmp_path


@pytest.mark.asyncio
async def test_session_sandbox_manager_provisions_from_manifest_sandbox(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    context = await _seed_context(session_factory, object_store=object_store)

    credential_resolver = FakeOrganizationCredentialResolver(
        {"E2B_API_KEY": "manifest-e2b-key"}
    )
    local_backend = LocalSessionSandboxBackend()
    registry = SessionSandboxBackendRegistry(
        {ExecutionBackendProvider.E2B: local_backend}
    )
    manager = SessionSandboxManager(
        session_factory,
        object_store=object_store,
        source_snapshot_bucket="source-bucket",
        credential_resolver=credential_resolver,
        backend_registry=registry,
    )

    acquisition = await manager.acquire_for_tool_execution(
        RuntimeToolExecutionContext(
            session_id=context["session_id"],
            message_id=context["message_id"],
            attempt=1,
            version_id=context["version_id"],
        ),
        runtime_environment={"OPENAI_API_KEY": "sk-test"},
    )

    assert acquisition.provisioned is True
    assert acquisition.sandbox.sandbox_id is not None

    async with session_factory() as session:
        record = await session.get(SessionSandbox, acquisition.session_sandbox_id)
        assert record is not None
        assert record.session_id == context["session_id"]
        assert record.version_id == context["version_id"]
        assert record.provider is ExecutionBackendProvider.E2B
        assert record.status is SessionSandboxStatus.ACTIVE
        assert record.provider_handle_json == {
            "sandbox_id": acquisition.sandbox.sandbox_id,
            "backend_name": acquisition.sandbox.backend_name,
        }

    assert credential_resolver.calls == [
        ("org_123", "E2B_API_KEY", True),
    ]


@pytest.mark.asyncio
async def test_local_session_backend_reconnects_sandbox_from_shared_root(
    tmp_path: Path,
) -> None:
    backend = LocalSessionSandboxBackend(root_dir=tmp_path)
    sandbox = await backend.provision_sandbox(
        SessionSandboxProvisionRequest(
            session_id="sess_123",
            message_id="msg_123",
            attempt=1,
            runtime_environment={},
            credentials=ResolvedSandboxCredentials(
                provider=ExecutionBackendProvider.E2B,
                api_key="test-e2b-key",
            ),
            prepared_runtime=None,
            timeout_seconds=30,
            metadata={},
        )
    )
    reconnected = None
    try:
        await sandbox.make_dir(f"{sandbox.workspace_root}/reports")
        await sandbox.write_file(f"{sandbox.workspace_root}/reports/summary.txt", b"ok")
        provider_handle = backend.build_provider_handle(sandbox)

        assert provider_handle["root_dir"].startswith(str(tmp_path))

        other_backend = LocalSessionSandboxBackend(root_dir=tmp_path)
        reconnected = await other_backend.connect_sandbox(
            credentials=ResolvedSandboxCredentials(
                provider=ExecutionBackendProvider.E2B,
                api_key="test-e2b-key",
            ),
            provider_handle_json=provider_handle,
            timeout_seconds=30,
        )

        assert (
            await reconnected.read_file(
                f"{reconnected.workspace_root}/reports/summary.txt"
            )
            == b"ok"
        )
    finally:
        await (reconnected or sandbox).close()


@pytest.mark.asyncio
async def test_session_sandbox_manager_passes_session_internet_access_to_backend(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    context = await _seed_context(session_factory, object_store=object_store)

    async with session_factory() as session:
        session_record = await session.get(Session, context["session_id"])
        assert session_record is not None
        session_record.internet_access = True
        await session.commit()

    class RecordingBackend(LocalSessionSandboxBackend):
        def __init__(self) -> None:
            super().__init__()
            self.requests: list[SessionSandboxProvisionRequest] = []

        async def provision_sandbox(
            self,
            request: SessionSandboxProvisionRequest,
        ):
            self.requests.append(request)
            return await super().provision_sandbox(request)

    backend = RecordingBackend()
    manager = SessionSandboxManager(
        session_factory,
        object_store=object_store,
        source_snapshot_bucket="source-bucket",
        credential_resolver=FakeOrganizationCredentialResolver(
            {"E2B_API_KEY": "manifest-e2b-key"}
        ),
        backend_registry=SessionSandboxBackendRegistry(
            {ExecutionBackendProvider.E2B: backend}
        ),
    )

    acquisition = await manager.acquire_for_tool_execution(
        RuntimeToolExecutionContext(
            session_id=context["session_id"],
            message_id=context["message_id"],
            attempt=1,
            version_id=context["version_id"],
        ),
        runtime_environment={},
    )

    assert [request.internet_access for request in backend.requests] == [True]
    async with session_factory() as session:
        record = await session.get(SessionSandbox, acquisition.session_sandbox_id)
        assert record is not None
        assert record.metadata_json is not None
        assert record.metadata_json["internet_access"] is True

    await acquisition.sandbox.close()


@pytest.mark.asyncio
async def test_local_session_sandbox_materializes_bundle_even_with_prepared_runtime(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    context = await _seed_context(
        session_factory,
        object_store=object_store,
        include_prepared_runtime=True,
    )

    credential_resolver = FakeOrganizationCredentialResolver(
        {"E2B_API_KEY": "manifest-e2b-key"}
    )
    manager = SessionSandboxManager(
        session_factory,
        object_store=object_store,
        source_snapshot_bucket="source-bucket",
        credential_resolver=credential_resolver,
        backend_registry=SessionSandboxBackendRegistry(
            {ExecutionBackendProvider.E2B: LocalSessionSandboxBackend()}
        ),
    )

    acquisition = await manager.acquire_for_tool_execution(
        RuntimeToolExecutionContext(
            session_id=context["session_id"],
            message_id=context["message_id"],
            attempt=1,
            version_id=context["version_id"],
        ),
        runtime_environment={},
    )

    assert (
        await acquisition.sandbox.path_exists(
            f"{acquisition.sandbox.bundle_root}/bundle.txt"
        )
        is True
    )


class RecordingCostTracker:
    def __init__(self) -> None:
        self.llm_calls: list[dict[str, object]] = []
        self.sandbox_calls: list[dict[str, object]] = []
        self.sandbox_call_providers: list[ExecutionBackendProvider] = []

    async def record_llm_call(self, **kwargs: object) -> str | None:
        self.llm_calls.append(dict(kwargs))
        return None

    async def record_e2b_sandbox_runtime(self, **kwargs: object) -> str | None:
        self.sandbox_call_providers.append(ExecutionBackendProvider.E2B)
        self.sandbox_calls.append(dict(kwargs))
        return "cost_fake"

    async def record_modal_sandbox_runtime(self, **kwargs: object) -> str | None:
        self.sandbox_call_providers.append(ExecutionBackendProvider.MODAL)
        self.sandbox_calls.append(dict(kwargs))
        return "cost_fake"


@pytest.mark.asyncio
async def test_session_sandbox_manager_records_cost_on_terminate(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    context = await _seed_context(
        session_factory,
        object_store=object_store,
        manifest_sandbox={"provider": "e2b"},
    )

    credential_resolver = FakeOrganizationCredentialResolver(
        {"E2B_API_KEY": "managed-e2b-key"},
        managed_names={"E2B_API_KEY"},
    )
    cost_tracker = RecordingCostTracker()
    manager = SessionSandboxManager(
        session_factory,
        object_store=object_store,
        source_snapshot_bucket="source-bucket",
        credential_resolver=credential_resolver,
        backend_registry=SessionSandboxBackendRegistry(
            {ExecutionBackendProvider.E2B: LocalSessionSandboxBackend()}
        ),
        cost_tracker=cost_tracker,
    )
    acquisition = await manager.acquire_for_tool_execution(
        RuntimeToolExecutionContext(
            session_id=context["session_id"],
            message_id=context["message_id"],
            attempt=1,
            version_id=context["version_id"],
        ),
        runtime_environment={},
    )
    await manager.terminate_session_sandbox(acquisition.session_sandbox_id)

    assert len(cost_tracker.sandbox_calls) == 1
    call = cost_tracker.sandbox_calls[0]
    attribution = call["attribution"]
    assert attribution.organization_id == "org_123"
    assert attribution.version_id == context["version_id"]
    assert attribution.session_id == context["session_id"]
    assert call["managed"] is True
    assert call["sandbox_id"] == acquisition.sandbox.sandbox_id


@pytest.mark.asyncio
async def test_session_sandbox_manager_records_modal_cost_on_terminate(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    context = await _seed_context(
        session_factory,
        object_store=object_store,
        manifest_sandbox={"provider": "modal"},
    )

    credential_resolver = FakeOrganizationCredentialResolver(
        {"MODAL_TOKEN": "ak-token:as-secret"},
        managed_names={"MODAL_TOKEN"},
    )
    cost_tracker = RecordingCostTracker()
    manager = SessionSandboxManager(
        session_factory,
        object_store=object_store,
        source_snapshot_bucket="source-bucket",
        credential_resolver=credential_resolver,
        backend_registry=SessionSandboxBackendRegistry(
            {ExecutionBackendProvider.MODAL: LocalSessionSandboxBackend()}
        ),
        cost_tracker=cost_tracker,
    )
    acquisition = await manager.acquire_for_tool_execution(
        RuntimeToolExecutionContext(
            session_id=context["session_id"],
            message_id=context["message_id"],
            attempt=1,
            version_id=context["version_id"],
        ),
        runtime_environment={},
    )
    await manager.terminate_session_sandbox(acquisition.session_sandbox_id)

    assert cost_tracker.sandbox_call_providers == [ExecutionBackendProvider.MODAL]
    assert len(cost_tracker.sandbox_calls) == 1
    assert cost_tracker.sandbox_calls[0]["managed"] is True
    assert cost_tracker.sandbox_calls[0]["sandbox_id"] == acquisition.sandbox.sandbox_id


@pytest.mark.asyncio
async def test_session_sandbox_manager_records_one_event_per_suspend_resume_cycle(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Suspend → resume → suspend must record two non-overlapping intervals."""
    object_store = InMemoryObjectStore()
    context = await _seed_context(
        session_factory,
        object_store=object_store,
        manifest_sandbox={"provider": "e2b"},
    )

    credential_resolver = FakeOrganizationCredentialResolver(
        {"E2B_API_KEY": "managed-e2b-key"},
        managed_names={"E2B_API_KEY"},
    )
    cost_tracker = RecordingCostTracker()
    # One shared backend instance so the in-memory sandbox registry survives
    # a suspend/reconnect cycle (mirrors a real E2B session backend).
    manager = SessionSandboxManager(
        session_factory,
        object_store=object_store,
        source_snapshot_bucket="source-bucket",
        credential_resolver=credential_resolver,
        backend_registry=SessionSandboxBackendRegistry(
            {ExecutionBackendProvider.E2B: LocalSessionSandboxBackend()}
        ),
        cost_tracker=cost_tracker,
    )
    tool_context = RuntimeToolExecutionContext(
        session_id=context["session_id"],
        message_id=context["message_id"],
        attempt=1,
        version_id=context["version_id"],
    )

    # Interval 1: provision → suspend.
    first_acquire = await manager.acquire_for_tool_execution(
        tool_context,
        runtime_environment={},
    )
    await manager.suspend_session_sandbox(first_acquire.session_sandbox_id)

    # Interval 2: reconnect → suspend.
    second_acquire = await manager.acquire_for_tool_execution(
        tool_context,
        runtime_environment={},
    )
    assert second_acquire.provisioned is False
    assert second_acquire.session_sandbox_id == first_acquire.session_sandbox_id
    await manager.suspend_session_sandbox(first_acquire.session_sandbox_id)

    # Terminate after suspend should not produce a third cost event.
    await manager.terminate_session_sandbox(first_acquire.session_sandbox_id)

    assert len(cost_tracker.sandbox_calls) == 2
    first, second = cost_tracker.sandbox_calls
    assert first["started_at"] <= first["ended_at"]
    assert second["started_at"] <= second["ended_at"]
    # The second interval must start no earlier than the first ended — i.e. we
    # don't bill the same seconds twice across suspend/resume.
    assert second["started_at"] >= first["ended_at"]


@pytest.mark.asyncio
async def test_session_sandbox_manager_does_not_record_cost_for_user_key(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    context = await _seed_context(session_factory, object_store=object_store)

    credential_resolver = FakeOrganizationCredentialResolver(
        {"E2B_API_KEY": "user-supplied-e2b"},
        managed_names=set(),
    )
    cost_tracker = RecordingCostTracker()
    manager = SessionSandboxManager(
        session_factory,
        object_store=object_store,
        source_snapshot_bucket="source-bucket",
        credential_resolver=credential_resolver,
        backend_registry=SessionSandboxBackendRegistry(
            {ExecutionBackendProvider.E2B: LocalSessionSandboxBackend()}
        ),
        cost_tracker=cost_tracker,
    )
    acquisition = await manager.acquire_for_tool_execution(
        RuntimeToolExecutionContext(
            session_id=context["session_id"],
            message_id=context["message_id"],
            attempt=1,
            version_id=context["version_id"],
        ),
        runtime_environment={},
    )
    await manager.terminate_session_sandbox(acquisition.session_sandbox_id)

    assert cost_tracker.sandbox_calls == []


@pytest.mark.asyncio
async def test_session_sandbox_manager_terminate_marks_closed(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    context = await _seed_context(session_factory, object_store=object_store)

    credential_resolver = FakeOrganizationCredentialResolver(
        {"E2B_API_KEY": "manifest-e2b-key"}
    )
    registry = SessionSandboxBackendRegistry(
        {ExecutionBackendProvider.E2B: LocalSessionSandboxBackend()}
    )
    manager = SessionSandboxManager(
        session_factory,
        object_store=object_store,
        source_snapshot_bucket="source-bucket",
        credential_resolver=credential_resolver,
        backend_registry=registry,
    )

    acquisition = await manager.acquire_for_tool_execution(
        RuntimeToolExecutionContext(
            session_id=context["session_id"],
            message_id=context["message_id"],
            attempt=1,
            version_id=context["version_id"],
        ),
        runtime_environment={},
    )
    await manager.terminate_session_sandbox(acquisition.session_sandbox_id)

    async with session_factory() as session:
        record = await session.get(SessionSandbox, acquisition.session_sandbox_id)
        assert record is not None
        assert record.status is SessionSandboxStatus.CLOSED
        assert record.provider_handle_json is None


def test_manifest_storage_mount_path_defaults_to_workspace_root() -> None:
    assert (
        _manifest_storage_mount_path(
            _build_stored_manifest_json(sandbox={"provider": "e2b"})
        )
        == "/workspace"
    )


def test_manifest_storage_mount_path_accepts_workspace_root() -> None:
    assert (
        _manifest_storage_mount_path(
            _build_stored_manifest_json(
                sandbox={"provider": "e2b", "storage_mount_path": "/workspace"}
            )
        )
        == "/workspace"
    )
    assert (
        _storage_mount_target(workspace_root="/workspace", mount_path="/workspace")
        == "/workspace"
    )


def test_build_gcsfuse_mount_script_quotes_arguments() -> None:
    script = _build_gcsfuse_mount_script(
        bucket="my bucket",
        only_dir="sessions/sess_123",
        key_directory="/tmp/dari-gcsfuse/sb_1",
        key_path="/tmp/dari-gcsfuse/sb_1/key.json",
        mount_target="/workspace",
    )
    assert "gcsfuse" in script
    assert "'my bucket'" in script
    assert "/tmp/dari-gcsfuse/sb_1/key.json" in script
    assert "/workspace" in script


def test_build_gcsfuse_mount_script_allows_workspace_root_target() -> None:
    script = _build_gcsfuse_mount_script(
        bucket="my-bucket",
        only_dir="sessions/sess_123",
        key_directory="/tmp/dari-gcsfuse/sb_1",
        key_path="/tmp/dari-gcsfuse/sb_1/key.json",
        mount_target="/workspace",
    )
    assert "gcsfuse" in script
    assert "MOUNT_TARGET=/workspace" in script


async def _write_storage_binding_credential(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    credential_name: str,
    sa_json: dict[str, object],
) -> str:
    from agent_host.db import OrganizationCredential

    credential_id = "cred_binding_123"
    async with session_factory() as session:
        session.add(
            OrganizationCredential(
                id=credential_id,
                organization_id="org_123",
                name=credential_name,
                ciphertext=json.dumps(sa_json),
                kms_key_name="test-kms",
                fingerprint="sha-binding",
                description=None,
                created_by_user_id="usr_123",
                updated_by_user_id="usr_123",
                last_used_at=None,
            )
        )
        await session.commit()
    return credential_id


@pytest.mark.asyncio
async def test_storage_binding_loader_raises_when_missing(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from agent_host.execution.sandboxes.sessions import _load_storage_binding

    async with session_factory() as session:
        with pytest.raises(RuntimeError):
            await _load_storage_binding(session, "sb_missing")


@pytest.mark.asyncio
async def test_storage_binding_loader_returns_none_when_unset(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from agent_host.execution.sandboxes.sessions import _load_storage_binding

    async with session_factory() as session:
        result = await _load_storage_binding(session, None)
        assert result is None


@pytest.mark.asyncio
async def test_storage_binding_loader_returns_record(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from agent_host.execution.sandboxes.sessions import _load_storage_binding

    async with session_factory() as session:
        user = User(
            id="usr_123",
            supabase_user_id="sup_usr_123",
            email="user@example.test",
            display_name="User",
        )
        organization = Organization(
            id="org_123",
            name="Test Org",
            slug="test-org",
            created_by_user_id=user.id,
            personal_owner_user_id=None,
        )
        binding = StorageBinding(
            id="sb_1",
            organization_id="org_123",
            provider=StorageBindingProvider.GCS,
            name="workspace",
            bucket="my-bucket",
            base_prefix="root",
            service_account_key_credential_name="GCS_SA_KEY",
            created_by_user_id=user.id,
            updated_by_user_id=user.id,
        )
        session.add_all([user, organization, binding])
        await session.commit()

    async with session_factory() as session:
        result = await _load_storage_binding(session, "sb_1")
        assert result is not None
        assert result.bucket == "my-bucket"


@pytest.mark.asyncio
async def test_acquire_for_prepared_execution_materializes_file_attachment() -> None:
    object_store = InMemoryObjectStore()
    await object_store.write_object(
        bucket="attachments",
        object_key="msg_123/file.txt",
        content_type="text/plain",
        payload=b"hello",
    )
    sandbox = RecordingRuntimeSandbox()
    manager = SessionSandboxManager(
        session_factory=object(),
        object_store=object_store,
        source_snapshot_bucket="source-bucket",
        credential_resolver=object(),
        backend_registry=SessionSandboxBackendRegistry({}),
    )

    async def acquire_for_tool_execution(
        tool_context: RuntimeToolExecutionContext,
        *,
        runtime_environment: dict[str, str],
    ):
        assert tool_context.session_id == "sess_123"
        assert runtime_environment == {"OPENAI_API_KEY": "sk-test"}
        return session_sandboxes.SessionSandboxAcquireResult(
            session_sandbox_id="ssbx_123",
            sandbox=sandbox,
            provisioned=False,
        )

    manager.acquire_for_tool_execution = acquire_for_tool_execution  # type: ignore[method-assign]
    prepared = PreparedSessionExecution(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        version_id="ver_123",
        harness_kind="pi",
        harness_protocol="dari-runtime-v1",
        message_parts=[
            {"type": "text", "text": "ignored"},
            {
                "type": "file",
                "bucket": "attachments",
                "storage_key": "msg_123/file.txt",
                "workspace_path": "inputs/file.txt",
            },
        ],
        version_runtime_metadata_json=None,
    )

    acquisition = await manager.acquire_for_prepared_execution(
        prepared,
        runtime_environment={"OPENAI_API_KEY": "sk-test"},
    )

    assert acquisition.session_sandbox_id == "ssbx_123"
    assert sandbox.writes["/workspace/inputs/file.txt"] == b"hello"


@pytest.mark.asyncio
async def test_prepared_attachment_validation_errors() -> None:
    manager = SessionSandboxManager(
        session_factory=object(),
        object_store=InMemoryObjectStore(),
        source_snapshot_bucket="source-bucket",
        credential_resolver=object(),
        backend_registry=SessionSandboxBackendRegistry({}),
    )
    sandbox = RecordingRuntimeSandbox()

    with pytest.raises(RuntimeError, match="message parts must be objects"):
        await manager._materialize_prepared_message_attachments(
            sandbox=sandbox,
            message_parts=["not-a-dict"],  # type: ignore[list-item]
        )
    with pytest.raises(RuntimeError, match="field 'bucket' is required"):
        await manager._materialize_prepared_message_attachments(
            sandbox=sandbox,
            message_parts=[
                {
                    "type": "file",
                    "storage_key": "key",
                    "workspace_path": "inputs/file.txt",
                }
            ],
        )
    with pytest.raises(RuntimeError, match="workspace_path must stay"):
        await manager._materialize_prepared_message_attachments(
            sandbox=sandbox,
            message_parts=[
                {
                    "type": "file",
                    "bucket": "attachments",
                    "storage_key": "key",
                    "workspace_path": "../outside.txt",
                }
            ],
        )


@pytest.mark.asyncio
async def test_reconnect_and_connect_existing_branches() -> None:
    sandbox = RecordingRuntimeSandbox()
    backend = RecordingSessionBackend(connect_result=sandbox)
    manager = SessionSandboxManager(
        session_factory=object(),
        object_store=InMemoryObjectStore(),
        source_snapshot_bucket="source-bucket",
        credential_resolver=object(),
        backend_registry=SessionSandboxBackendRegistry(
            {ExecutionBackendProvider.E2B: backend}
        ),
    )
    session_sandbox = _session_sandbox_record(
        provider_handle_json={"sandbox_id": "sandbox_123"}
    )
    context = _loaded_context(
        session_sandbox=session_sandbox,
        provider_handle_json={"sandbox_id": "sandbox_123"},
    )

    async def load_existing_context(session_sandbox_id: str):
        assert session_sandbox_id == "ssbx_123"
        return context

    manager._load_existing_context = load_existing_context  # type: ignore[method-assign]
    manager._persist_active_handle = (  # type: ignore[method-assign]
        lambda **kwargs: _async_value("ssbx_123")
    )
    acquisition = await manager.connect_existing_session_sandbox(
        session_sandbox_id="ssbx_123"
    )
    assert acquisition.provisioned is False
    assert acquisition.sandbox is sandbox

    manager._load_existing_context = (  # type: ignore[method-assign]
        lambda session_sandbox_id: _async_value(_loaded_context(session_sandbox=None))
    )
    with pytest.raises(RuntimeError, match="Unknown session sandbox"):
        await manager.connect_existing_session_sandbox(
            session_sandbox_id="ssbx_missing"
        )

    manager._load_existing_context = load_existing_context  # type: ignore[method-assign]
    manager._try_reconnect_existing_handle = (  # type: ignore[method-assign]
        lambda **kwargs: _async_value(None)
    )
    with pytest.raises(RuntimeError, match="is not available"):
        await manager.connect_existing_session_sandbox(session_sandbox_id="ssbx_123")


async def _async_value(value):
    return value


@pytest.mark.asyncio
async def test_acquire_existing_and_reconnect_or_provision_reuse_paths() -> None:
    manager = SessionSandboxManager(
        session_factory=object(),
        object_store=InMemoryObjectStore(),
        source_snapshot_bucket="source-bucket",
        credential_resolver=object(),
        backend_registry=SessionSandboxBackendRegistry({}),
    )
    context = _loaded_context()
    reconnected = session_sandboxes.SessionSandboxAcquireResult(
        session_sandbox_id="ssbx_123",
        sandbox=RecordingRuntimeSandbox(),
        provisioned=False,
    )

    manager._load_existing_context = (  # type: ignore[method-assign]
        lambda session_sandbox_id: _async_value(context)
    )

    async def reconnect_or_provision(**kwargs):
        assert kwargs["session_id"] == "sess_123"
        assert kwargs["message_id"] == "msg_123"
        assert kwargs["attempt"] == 2
        return reconnected

    manager._reconnect_or_provision = reconnect_or_provision  # type: ignore[method-assign]
    assert (
        await manager.acquire_existing_session_sandbox(
            session_sandbox_id="ssbx_123",
            session_id="sess_123",
            message_id="msg_123",
            attempt=2,
            runtime_environment={},
        )
    ) is reconnected

    manager._try_reconnect_existing_handle = (  # type: ignore[method-assign]
        lambda **kwargs: _async_value(reconnected)
    )
    manager._provision_and_persist_new_sandbox = (  # type: ignore[method-assign]
        lambda **kwargs: pytest.fail("should not provision")
    )
    assert (
        await session_sandboxes.SessionSandboxManager._reconnect_or_provision(
            manager,
            context=context,
            session_id="sess_123",
            message_id="msg_123",
            attempt=1,
            runtime_environment={},
        )
    ) is reconnected


@pytest.mark.asyncio
async def test_try_connect_provider_handle_passes_runtime_environment() -> None:
    backend = RecordingSessionBackend(connect_result=RecordingRuntimeSandbox())
    manager = SessionSandboxManager(
        session_factory=object(),
        object_store=InMemoryObjectStore(),
        source_snapshot_bucket="source-bucket",
        credential_resolver=object(),
        backend_registry=SessionSandboxBackendRegistry(
            {ExecutionBackendProvider.E2B: backend}
        ),
    )

    connected = await manager._try_connect_provider_handle(
        credentials=ResolvedSandboxCredentials(
            provider=ExecutionBackendProvider.E2B,
            api_key="test-key",
        ),
        provider_handle_json={"sandbox_id": "sandbox_123"},
        runtime_environment={"OPENAI_API_KEY": "sk-test"},
    )

    assert connected is backend.connect_result
    assert backend.connect_requests[-1]["runtime_environment"] == {
        "OPENAI_API_KEY": "sk-test"
    }


@pytest.mark.asyncio
async def test_try_reconnect_existing_handle_failure_and_cleanup_paths() -> None:
    manager = SessionSandboxManager(
        session_factory=object(),
        object_store=InMemoryObjectStore(),
        source_snapshot_bucket="source-bucket",
        credential_resolver=object(),
        backend_registry=SessionSandboxBackendRegistry({}),
    )
    assert (
        await manager._try_reconnect_existing_handle(
            context=_loaded_context(provider_handle_json=None),
            session_id="sess_123",
        )
        is None
    )

    manager._try_connect_provider_handle = (  # type: ignore[method-assign]
        lambda **kwargs: _async_value(None)
    )
    assert (
        await manager._try_reconnect_existing_handle(
            context=_loaded_context(provider_handle_json={"sandbox_id": "sandbox_123"}),
            session_id="sess_123",
        )
        is None
    )

    sandbox = RecordingRuntimeSandbox()
    manager._try_connect_provider_handle = (  # type: ignore[method-assign]
        lambda **kwargs: _async_value(sandbox)
    )

    persisted_kwargs = None

    async def persist_active_handle(**kwargs) -> str:
        nonlocal persisted_kwargs
        persisted_kwargs = kwargs
        return "ssbx_123"

    manager = SessionSandboxManager(
        session_factory=object(),
        object_store=InMemoryObjectStore(),
        source_snapshot_bucket="source-bucket",
        credential_resolver=object(),
        backend_registry=SessionSandboxBackendRegistry(
            {ExecutionBackendProvider.E2B: RecordingSessionBackend()}
        ),
    )
    connected = RecordingRuntimeSandbox()
    connected.sandbox_id = "sandbox_connected"
    manager._try_connect_provider_handle = (  # type: ignore[method-assign]
        lambda **kwargs: _async_value(connected)
    )
    manager._persist_active_handle = persist_active_handle  # type: ignore[method-assign]
    result = await manager._try_reconnect_existing_handle(
        context=_loaded_context(provider_handle_json={"sandbox_id": "sandbox_123"}),
        session_id="sess_123",
    )
    assert result is not None
    assert persisted_kwargs is not None
    assert persisted_kwargs["provider_handle_json"] == {
        "sandbox_id": "sandbox_connected",
        "backend_name": "test",
    }

    manager = SessionSandboxManager(
        session_factory=object(),
        object_store=InMemoryObjectStore(),
        source_snapshot_bucket="source-bucket",
        credential_resolver=object(),
        backend_registry=SessionSandboxBackendRegistry({}),
    )
    manager._try_connect_provider_handle = (  # type: ignore[method-assign]
        lambda **kwargs: _async_value(sandbox)
    )

    async def fail_mount(**kwargs) -> None:
        raise RuntimeError("mount failed")

    manager._mount_storage_binding = fail_mount  # type: ignore[method-assign]
    assert (
        await manager._try_reconnect_existing_handle(
            context=_loaded_context(provider_handle_json={"sandbox_id": "sandbox_123"}),
            session_id="sess_123",
        )
        is None
    )
    assert sandbox.closed is True


@pytest.mark.asyncio
async def test_provision_new_sandbox_managed_bundle_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    object_store = InMemoryObjectStore()
    await object_store.write_object(
        bucket="source-bucket",
        object_key="source-snapshots/src_123/source.tar.gz",
        content_type="application/gzip",
        payload=_build_bundle_archive_bytes({"dari.yml": b"name: support-agent\n"}),
    )
    sandbox = RecordingRuntimeSandbox()
    backend = RecordingSessionBackend(sandbox)
    manager = SessionSandboxManager(
        session_factory=object(),
        object_store=object_store,
        source_snapshot_bucket="source-bucket",
        credential_resolver=object(),
        backend_registry=SessionSandboxBackendRegistry(
            {ExecutionBackendProvider.E2B: backend}
        ),
    )
    calls: list[tuple[str | None, str]] = []

    async def materialize_source_bundle(**kwargs) -> None:
        calls.append((kwargs.get("target_root"), kwargs["source_bundle_key"]))

    async def materialize_extensions(**kwargs) -> None:
        calls.append(("extensions", kwargs["version"].id))

    manager._materialize_source_bundle = materialize_source_bundle  # type: ignore[method-assign]
    manager._materialize_managed_extensions = materialize_extensions  # type: ignore[method-assign]
    version = _version_record(
        manifest_json={
            **_build_stored_manifest_json(sandbox={"provider": "e2b"}),
            "skills": [
                {
                    "name": "review",
                    "source_path": "skills/review",
                    "skill_file": "skills/review/SKILL.md",
                    "description": "Review code changes.",
                }
            ],
            "extensions": [
                {"name": "guardrails", "source_path": "extensions/guardrails"}
            ],
        }
    )

    await manager._provision_new_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        version=version,
        source_bundle_bucket="source-bucket",
        source_bundle_sha256=None,
        source_bundle_size_bytes=None,
        credentials=ResolvedSandboxCredentials(
            provider=ExecutionBackendProvider.E2B,
            api_key="sk-test",
        ),
        prepared_runtime=PreparedRuntimeDescriptor(
            provider=ExecutionBackendProvider.E2B,
            template_id="tpl_123",
        ),
        runtime_environment={},
    )

    assert calls == [
        (
            "/workspace/.dari/agent-resources/source-bundle",
            "source-snapshots/src_123/source.tar.gz",
        ),
        ("extensions", "ver_123"),
    ]
    assert backend.provision_requests[0].prepared_runtime is not None

    async def raise_materialize(**kwargs) -> None:
        raise RuntimeError("materialize failed")

    manager._materialize_source_bundle = raise_materialize  # type: ignore[method-assign]
    monkeypatch.setattr(
        session_sandboxes, "_needs_runtime_source_bundle", lambda version: True
    )
    with pytest.raises(RuntimeError, match="materialize failed"):
        await manager._provision_new_sandbox(
            session_id="sess_123",
            message_id="msg_123",
            attempt=1,
            version=version,
            source_bundle_bucket="source-bucket",
            source_bundle_sha256=None,
            source_bundle_size_bytes=None,
            credentials=ResolvedSandboxCredentials(
                provider=ExecutionBackendProvider.E2B,
                api_key="sk-test",
            ),
            prepared_runtime=PreparedRuntimeDescriptor(
                provider=ExecutionBackendProvider.E2B,
                template_id="tpl_123",
            ),
            runtime_environment={},
        )
    assert sandbox.closed is True


@pytest.mark.asyncio
async def test_materialize_managed_extensions_success_and_failure() -> None:
    manager = SessionSandboxManager(
        session_factory=object(),
        object_store=InMemoryObjectStore(),
        source_snapshot_bucket="source-bucket",
        credential_resolver=object(),
        backend_registry=SessionSandboxBackendRegistry({}),
    )
    version_without_extensions = _version_record()
    sandbox = RecordingRuntimeSandbox()
    await manager._materialize_managed_extensions(
        sandbox=sandbox,
        version=version_without_extensions,
    )
    assert sandbox.commands == []

    version = _version_record(
        manifest_json={
            **_build_stored_manifest_json(sandbox={"provider": "e2b"}),
            "extensions": [
                {"name": "guardrails", "source_path": "extensions/guardrails"}
            ],
        }
    )
    sandbox = RecordingRuntimeSandbox()
    await manager._materialize_managed_extensions(sandbox=sandbox, version=version)
    assert "guardrails" in sandbox.commands[0]
    assert "npm install" in sandbox.commands[0]

    failing = RecordingRuntimeSandbox(
        run_results=[
            SandboxCommandResult(
                exit_code=1,
                stdout="",
                stderr="copy failed",
            )
        ]
    )
    with pytest.raises(RuntimeError, match="copy failed"):
        await manager._materialize_managed_extensions(sandbox=failing, version=version)


@pytest.mark.asyncio
async def test_materialize_source_bundle_error_messages() -> None:
    object_store = InMemoryObjectStore()
    await object_store.write_object(
        bucket="source-bucket",
        object_key="source-snapshots/src_123/source.tar.gz",
        content_type="application/gzip",
        payload=b"archive",
    )
    manager = SessionSandboxManager(
        session_factory=object(),
        object_store=object_store,
        source_snapshot_bucket="source-bucket",
        credential_resolver=object(),
        backend_registry=SessionSandboxBackendRegistry({}),
    )
    scratch_failure = RecordingRuntimeSandbox(
        run_results=[
            SandboxCommandResult(
                exit_code=1,
                stdout="",
                stderr="mkdir failed",
                error="permission denied",
            )
        ]
    )
    with pytest.raises(RuntimeError, match="scratch space.*mkdir failed"):
        await manager._materialize_source_bundle(
            sandbox=scratch_failure,
            source_bundle_bucket="source-bucket",
            source_bundle_key="source-snapshots/src_123/source.tar.gz",
        )

    extraction_failure = RecordingRuntimeSandbox(
        run_results=[
            SandboxCommandResult(exit_code=0, stdout="", stderr=""),
            SandboxCommandResult(
                exit_code=1,
                stdout="",
                stderr="tar failed",
                error="bad archive",
            ),
        ]
    )
    with pytest.raises(RuntimeError, match="tar failed.*bad archive"):
        await manager._materialize_source_bundle(
            sandbox=extraction_failure,
            source_bundle_bucket="source-bucket",
            source_bundle_key="source-snapshots/src_123/source.tar.gz",
        )


@pytest.mark.asyncio
async def test_mount_storage_binding_validation_and_failure_paths() -> None:
    binding = SimpleNamespace(
        id="sb_123",
        provider=StorageBindingProvider.GCS,
        bucket="workspace-bucket",
        base_prefix="root",
        service_account_key_credential_name="GCS_SA_KEY",
    )
    manager = SessionSandboxManager(
        session_factory=object(),
        object_store=InMemoryObjectStore(),
        source_snapshot_bucket="source-bucket",
        credential_resolver=FakeOrganizationCredentialResolver(
            {"GCS_SA_KEY": "not-json"}
        ),
        backend_registry=SessionSandboxBackendRegistry({}),
    )
    with pytest.raises(RuntimeError, match="valid JSON"):
        await manager._mount_storage_binding(
            sandbox=RecordingRuntimeSandbox(),
            organization_id="org_123",
            session_id="sess_123",
            storage_binding=binding,  # type: ignore[arg-type]
            mount_path="/workspace",
        )

    manager._credential_resolver = FakeOrganizationCredentialResolver(
        {"GCS_SA_KEY": "[]"}
    )
    with pytest.raises(RuntimeError, match="JSON object"):
        await manager._mount_storage_binding(
            sandbox=RecordingRuntimeSandbox(),
            organization_id="org_123",
            session_id="sess_123",
            storage_binding=binding,  # type: ignore[arg-type]
            mount_path="/workspace",
        )

    manager._credential_resolver = FakeOrganizationCredentialResolver(
        {"GCS_SA_KEY": '{"client_email":"svc@example.test"}'}
    )
    unknown_failure = RecordingRuntimeSandbox(run_results=[None])
    with pytest.raises(RuntimeError, match="unknown reason"):
        await manager._mount_storage_binding(
            sandbox=unknown_failure,
            organization_id="org_123",
            session_id="sess_123",
            storage_binding=binding,  # type: ignore[arg-type]
            mount_path="/workspace",
        )

    mount_failure = RecordingRuntimeSandbox(
        run_results=[
            SandboxCommandResult(
                exit_code=1,
                stdout="mount stdout",
                stderr="mount stderr",
                error="mount error",
            )
        ]
    )
    with pytest.raises(RuntimeError, match="mount stderr.*mount stdout.*mount error"):
        await manager._mount_storage_binding(
            sandbox=mount_failure,
            organization_id="org_123",
            session_id="sess_123",
            storage_binding=binding,  # type: ignore[arg-type]
            mount_path="/workspace",
        )


@pytest.mark.asyncio
async def test_context_loaders_and_persistence_edge_cases(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    manager = SessionSandboxManager(
        session_factory,
        object_store=InMemoryObjectStore(),
        source_snapshot_bucket="source-bucket",
        credential_resolver=FakeOrganizationCredentialResolver(
            {"E2B_API_KEY": "manifest-e2b-key"},
            managed_names={"E2B_API_KEY"},
        ),
        backend_registry=SessionSandboxBackendRegistry({}),
    )
    with pytest.raises(RuntimeError, match="Unknown version"):
        await manager._load_prepare_context(
            tool_context=RuntimeToolExecutionContext(
                session_id="sess_missing",
                message_id="msg_123",
                attempt=1,
                version_id="ver_missing",
            ),
            session_sandbox_id=None,
        )
    with pytest.raises(RuntimeError, match="Unknown session sandbox"):
        await manager._load_existing_context("ssbx_missing")

    async with session_factory() as session:
        session.add(
            _session_sandbox_record(
                session_id="sess_missing",
                version_id="ver_missing",
                provider_handle_json={"sandbox_id": "sandbox_123"},
            )
        )
        await session.commit()

    with pytest.raises(RuntimeError, match="pinned to a missing version"):
        await manager._load_existing_context("ssbx_123")

    async with session_factory() as session:
        record = await session.get(SessionSandbox, "ssbx_123")
        assert record is not None
        await session.delete(record)
        session.add(
            _session_sandbox_record(
                session_id="sess_other",
                version_id="ver_123",
                provider_handle_json={"sandbox_id": "sandbox_123"},
            )
        )
        session.add(_version_record())
        await session.commit()

    with pytest.raises(RuntimeError, match="belongs to a missing session"):
        await manager._load_existing_context("ssbx_123")

    async with session_factory() as session:
        with pytest.raises(RuntimeError, match="does not belong"):
            await manager._load_session_sandbox_record(
                session,
                session_id="sess_123",
                session_sandbox_id="ssbx_123",
            )

    with pytest.raises(RuntimeError, match="session_id is required"):
        await manager._persist_active_handle(
            session_sandbox_id=None,
            session_id=None,
            version_id="ver_123",
            provider=ExecutionBackendProvider.E2B,
            provider_handle_json={},
            metadata_json={},
            provisioned_now=True,
            credentials=ResolvedSandboxCredentials(
                provider=ExecutionBackendProvider.E2B,
                api_key="sk-test",
            ),
            manifest_json=_build_stored_manifest_json(sandbox={"provider": "e2b"}),
        )


@pytest.mark.asyncio
async def test_cost_and_credential_helper_edge_cases(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    manager_without_tracker = SessionSandboxManager(
        session_factory,
        object_store=InMemoryObjectStore(),
        source_snapshot_bucket="source-bucket",
        credential_resolver=FakeOrganizationCredentialResolver({}),
        backend_registry=SessionSandboxBackendRegistry({}),
    )
    await manager_without_tracker._record_sandbox_runtime_cost(
        context=_loaded_context(session_sandbox=_session_sandbox_record()),
        ended_at=datetime.now(tz=UTC),
    )

    manager = SessionSandboxManager(
        session_factory,
        object_store=InMemoryObjectStore(),
        source_snapshot_bucket="source-bucket",
        credential_resolver=FakeOrganizationCredentialResolver({}),
        backend_registry=SessionSandboxBackendRegistry({}),
        cost_tracker=RecordingCostTracker(),
    )
    await manager._record_sandbox_runtime_cost(
        context=_loaded_context(session_sandbox=None),
        ended_at=datetime.now(tz=UTC),
    )
    await manager._record_sandbox_runtime_cost(
        context=_loaded_context(
            session_sandbox=_session_sandbox_record(
                metadata_json={"cost_tracking": {"started_at": "not-a-date"}}
            )
        ),
        ended_at=datetime.now(tz=UTC),
    )

    assert session_sandboxes._cost_tracking_metadata_from_existing(None) == {}
    assert (
        session_sandboxes._cost_tracking_metadata_from_existing(
            {"cost_tracking": "not-a-dict"}
        )
        == {}
    )
    assert session_sandboxes._extract_sandbox_resources({"not": "a manifest"}) == (
        None,
        None,
    )
    assert session_sandboxes._extract_sandbox_resources(
        _build_stored_manifest_json(sandbox={"provider": "e2b"})
    ) == (None, None)
    assert session_sandboxes._load_manifest_prepared_runtime_descriptor(None) is None
    assert session_sandboxes._managed_key_for(object(), "E2B_API_KEY") is None
    assert (
        session_sandboxes._managed_key_for(
            FakeOrganizationCredentialResolver(
                {"E2B_API_KEY": " sk-test "},
                managed_names={"E2B_API_KEY"},
            ),
            "E2B_API_KEY",
        )
        == "sk-test"
    )

    with pytest.raises(RuntimeError, match="Missing explicit sandbox credential"):
        await session_sandboxes._resolve_explicit_one(
            FakeOrganizationCredentialResolver(
                {"E2B_API_KEY": "managed"},
                managed_names={"E2B_API_KEY"},
            ),
            "org_123",
            "E2B_API_KEY",
            touch_last_used=True,
        )


@pytest.mark.asyncio
async def test_provision_mount_failure_closes_sandbox_for_non_workspace_mount(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    object_store = InMemoryObjectStore()
    await object_store.write_object(
        bucket="source-bucket",
        object_key="source-snapshots/src_123/source.tar.gz",
        content_type="application/gzip",
        payload=_build_bundle_archive_bytes({"dari.yml": b"name: support-agent\n"}),
    )
    sandbox = RecordingRuntimeSandbox()
    backend = RecordingSessionBackend(sandbox)
    manager = SessionSandboxManager(
        session_factory=object(),
        object_store=object_store,
        source_snapshot_bucket="source-bucket",
        credential_resolver=object(),
        backend_registry=SessionSandboxBackendRegistry(
            {ExecutionBackendProvider.E2B: backend}
        ),
    )

    async def fail_mount(**kwargs) -> None:
        assert kwargs["mount_path"] == "/mnt/workspace"
        raise RuntimeError("mount failed")

    manager._mount_storage_binding = fail_mount  # type: ignore[method-assign]
    monkeypatch.setattr(
        session_sandboxes,
        "_manifest_storage_mount_path",
        lambda manifest_json: "/mnt/workspace",
    )

    with pytest.raises(RuntimeError, match="mount failed"):
        await manager._provision_and_persist_new_sandbox(
            context=_loaded_context(storage_binding=object()),
            session_id="sess_123",
            message_id="msg_123",
            attempt=1,
            runtime_environment={},
        )

    assert sandbox.closed is True


@pytest.mark.asyncio
async def test_suspend_session_sandbox_handles_missing_and_unreachable_handles(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    manager = SessionSandboxManager(
        session_factory,
        object_store=InMemoryObjectStore(),
        source_snapshot_bucket="source-bucket",
        credential_resolver=FakeOrganizationCredentialResolver(
            {"E2B_API_KEY": "manifest-e2b-key"},
            managed_names={"E2B_API_KEY"},
        ),
        backend_registry=SessionSandboxBackendRegistry(
            {ExecutionBackendProvider.E2B: RecordingSessionBackend(connect_raises=True)}
        ),
    )
    async with session_factory() as session:
        user = User(
            id="usr_123",
            supabase_user_id="sup_usr_123",
            email="user@example.test",
            display_name="User",
        )
        organization = Organization(
            id="org_123",
            name="Test Org",
            slug="test-org",
            created_by_user_id=user.id,
            personal_owner_user_id=None,
        )
        agent = Agent(
            id="agt_123",
            name="support-agent",
            organization_id=organization.id,
            active_version_id="ver_123",
        )
        version = _version_record()
        session_record = Session(
            id="sess_123",
            organization_id=organization.id,
            agent_id=agent.id,
            version_id=version.id,
            storage_binding_id=None,
            status=SessionStatus.IDLE.value,
            last_message_id=None,
            last_message_status=None,
        )
        second_session_record = Session(
            id="sess_456",
            organization_id=organization.id,
            agent_id=agent.id,
            version_id=version.id,
            storage_binding_id=None,
            status=SessionStatus.IDLE.value,
            last_message_id=None,
            last_message_status=None,
        )
        no_handle = _session_sandbox_record(
            provider_handle_json=None,
            metadata_json={
                "cost_tracking": {"started_at": datetime.now(tz=UTC).isoformat()}
            },
        )
        unreachable = _session_sandbox_record(
            session_id="sess_456",
            provider_handle_json={"sandbox_id": "missing"},
        )
        unreachable.id = "ssbx_456"
        session.add_all(
            [
                user,
                organization,
                agent,
                version,
                session_record,
                second_session_record,
                no_handle,
                unreachable,
            ]
        )
        await session.commit()

    await manager.suspend_session_sandbox("ssbx_123")
    await manager.suspend_session_sandbox("ssbx_456")

    async with session_factory() as session:
        no_handle_record = await session.get(SessionSandbox, "ssbx_123")
        unreachable_record = await session.get(SessionSandbox, "ssbx_456")

    assert no_handle_record is not None
    assert no_handle_record.status is SessionSandboxStatus.STOPPED
    assert unreachable_record is not None
    assert unreachable_record.status is SessionSandboxStatus.ERROR


@pytest.mark.asyncio
async def test_connection_and_mount_edge_branches() -> None:
    manager = SessionSandboxManager(
        session_factory=object(),
        object_store=InMemoryObjectStore(),
        source_snapshot_bucket="source-bucket",
        credential_resolver=FakeOrganizationCredentialResolver(
            {"GCS_SA_KEY": '{"client_email":"svc@example.test"}'}
        ),
        backend_registry=SessionSandboxBackendRegistry(
            {ExecutionBackendProvider.E2B: RecordingSessionBackend(connect_raises=True)}
        ),
    )

    assert (
        await manager._try_connect_existing(_loaded_context(provider_handle_json=None))
        is None
    )
    assert (
        await manager._try_connect_provider_handle(
            credentials=ResolvedSandboxCredentials(
                provider=ExecutionBackendProvider.E2B,
                api_key="sk-test",
            ),
            provider_handle_json={"sandbox_id": "missing"},
        )
        is None
    )
    await manager._mount_storage_binding(
        sandbox=RecordingRuntimeSandbox(),
        organization_id="org_123",
        session_id="sess_123",
        storage_binding=None,
        mount_path="/workspace",
    )

    unsupported_binding = SimpleNamespace(
        provider=SimpleNamespace(value="s3"),
    )
    with pytest.raises(RuntimeError, match="not supported"):
        await manager._mount_storage_binding(
            sandbox=RecordingRuntimeSandbox(),
            organization_id="org_123",
            session_id="sess_123",
            storage_binding=unsupported_binding,  # type: ignore[arg-type]
            mount_path="/workspace",
        )

    binding = SimpleNamespace(
        id="sb_123",
        provider=StorageBindingProvider.GCS,
        bucket="workspace-bucket",
        base_prefix="root",
        service_account_key_credential_name="GCS_SA_KEY",
    )
    success = RecordingRuntimeSandbox(
        run_results=[SandboxCommandResult(exit_code=0, stdout="", stderr="")]
    )
    await manager._mount_storage_binding(
        sandbox=success,
        organization_id="org_123",
        session_id="sess_123",
        storage_binding=binding,  # type: ignore[arg-type]
        mount_path="/workspace",
    )
    assert success.commands


@pytest.mark.asyncio
async def test_context_credential_and_metadata_edge_branches(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = SessionSandboxManager(
        session_factory,
        object_store=InMemoryObjectStore(),
        source_snapshot_bucket="fallback-bucket",
        credential_resolver=FakeOrganizationCredentialResolver({}),
        backend_registry=SessionSandboxBackendRegistry({}),
        cost_tracker=RecordingCostTracker(),
    )

    async with session_factory() as session:
        session.add(_version_record())
        await session.commit()

    with pytest.raises(RuntimeError, match="Unknown session"):
        await manager._load_prepare_context(
            tool_context=RuntimeToolExecutionContext(
                session_id="sess_missing",
                message_id="msg_123",
                attempt=1,
                version_id="ver_123",
            ),
            session_sandbox_id=None,
        )
    async with session_factory() as session:
        with pytest.raises(RuntimeError, match="Unknown session sandbox"):
            await manager._load_session_sandbox_record(
                session,
                session_id="sess_123",
                session_sandbox_id="ssbx_missing",
            )

    with pytest.raises(RuntimeError, match="managed E2B credentials"):
        await manager._resolve_sandbox_credentials(
            manifest_json=_build_stored_manifest_json(sandbox={"provider": "e2b"}),
            organization_id="org_123",
        )


@pytest.mark.asyncio
async def test_cost_status_and_helper_edge_branches(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    cost_tracker = RecordingCostTracker()
    manager = SessionSandboxManager(
        session_factory,
        object_store=InMemoryObjectStore(),
        source_snapshot_bucket="source-bucket",
        credential_resolver=FakeOrganizationCredentialResolver({}),
        backend_registry=SessionSandboxBackendRegistry({}),
        cost_tracker=cost_tracker,
    )
    naive_started_at = (
        datetime.now(tz=UTC).replace(tzinfo=None, microsecond=0).isoformat()
    )
    await manager._record_sandbox_runtime_cost(
        context=_loaded_context(
            session_sandbox=_session_sandbox_record(
                metadata_json={
                    "cost_tracking": {
                        "started_at": naive_started_at,
                        "managed": True,
                        "sandbox_id": "sandbox_123",
                    }
                }
            ),
            version=_version_record(
                manifest_json={
                    **_build_stored_manifest_json(sandbox={"provider": "e2b"}),
                    "sandbox": {
                        "provider": "e2b",
                        "resources": {"cpu": 2, "memory_mb": 4096},
                    },
                }
            ),
        ),
        ended_at=datetime.now(tz=UTC),
    )
    assert cost_tracker.sandbox_calls[0]["cpu_count"] == 2
    assert cost_tracker.sandbox_calls[0]["memory_mb"] == 4096

    await manager._clear_cost_interval_start("ssbx_missing")
    async with session_factory() as session:
        no_started = _session_sandbox_record()
        no_started.id = "ssbx_no_started"
        session.add(no_started)
        await session.commit()
    await manager._clear_cost_interval_start("ssbx_no_started")
    await manager._update_session_sandbox_status(
        "ssbx_missing",
        status=SessionSandboxStatus.CLOSED,
        provider_handle_json=None,
    )

    async with session_factory() as session:
        assert await session_sandboxes._load_source_snapshot(session, None) is None

    assert session_sandboxes._extract_sandbox_resources(
        {
            **_build_stored_manifest_json(sandbox={"provider": "e2b"}),
            "sandbox": {
                "provider": "e2b",
                "resources": {"cpu": 4, "memory_mb": 8192},
            },
        }
    ) == (4, 8192)
    with pytest.raises(RuntimeError, match="storage_mount_path"):
        session_sandboxes._storage_mount_target(
            workspace_root="/workspace",
            mount_path="/mnt/workspace",
        )
    with pytest.raises(RuntimeError, match="workspace_path"):
        await manager._materialize_prepared_message_attachments(
            sandbox=RecordingRuntimeSandbox(),
            message_parts=[
                {"type": "file", "bucket": "attachments", "storage_key": "key"}
            ],
        )


@pytest.mark.asyncio
async def test_explicit_resolver_and_prepared_runtime_descriptor_helpers() -> None:
    class ExplicitResolver:
        async def resolve_explicit_one(
            self,
            organization_id: str,
            name: str,
            *,
            touch_last_used: bool,
        ):
            return SimpleNamespace(
                organization_id=organization_id,
                name=name,
                value="explicit-value",
                managed=False,
                touch_last_used=touch_last_used,
            )

    credential = await session_sandboxes._resolve_explicit_one(
        ExplicitResolver(),
        "org_123",
        "E2B_API_KEY",
        touch_last_used=False,
    )
    assert credential.value == "explicit-value"
    assert credential.touch_last_used is False

    descriptor = session_sandboxes._load_manifest_prepared_runtime_descriptor(
        {
            "agent_host": {
                "manifest_sandbox_prepared_runtime": {
                    "provider": "e2b",
                    "template_id": "tpl_123",
                }
            }
        }
    )
    assert descriptor == PreparedRuntimeDescriptor(
        provider=ExecutionBackendProvider.E2B,
        template_id="tpl_123",
    )

    command = session_sandboxes._build_extension_dependency_install_command(
        "/workspace/.dari/agent-resources/extensions/review"
    )
    assert "package-lock.json" in command
