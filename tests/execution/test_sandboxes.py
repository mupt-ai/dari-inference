from __future__ import annotations

from types import SimpleNamespace

import pytest
from e2b.sandbox.commands.command_handle import CommandExitException

from agent_host.application import StoredOrganizationCredential
from agent_host.contracts import (
    CreateExecutionBackendRequest,
    E2BExecutionBackendConfig,
)
from agent_host.domain import ExecutionBackendProvider
from agent_host.execution import (
    DefaultExecutionBackendControlPlane,
    E2BRuntimeSandboxProvider,
    ExecutionBackendSandboxProviderFactory,
    ResolvedE2BExecutionBackendConfig,
    ResolvedExecutionBackend,
)
from agent_host.execution.e2b import control_plane as e2b_control_plane_module
from agent_host.execution.sandboxes import (
    E2BRuntimeSandbox,
    build_default_e2b_lifecycle,
)
from agent_host.execution.e2b import sandbox as e2b_sandbox_module


@pytest.mark.asyncio
async def test_e2b_runtime_sandbox_normalizes_non_zero_command_exits() -> None:
    class FakeCommands:
        def run(self, *args, **kwargs):  # noqa: ANN002, ANN003
            raise CommandExitException(
                stderr="boom",
                stdout="partial output",
                exit_code=7,
                error="command failed",
            )

    fake_sandbox = SimpleNamespace(
        sandbox_id="sbx_456",
        commands=FakeCommands(),
    )
    sandbox = E2BRuntimeSandbox(fake_sandbox)

    result = await sandbox.run_command(
        command=("python", "-c", "raise SystemExit(7)"),
        envs={"TEST": "1"},
        timeout_seconds=5.0,
    )

    assert result.exit_code == 7
    assert result.stdout == "partial output"
    assert result.stderr == "boom"
    assert result.error == "command failed"


@pytest.mark.asyncio
async def test_e2b_runtime_sandbox_treats_empty_error_as_none() -> None:
    class FakeCommands:
        def run(self, *args, **kwargs):  # noqa: ANN002, ANN003
            return SimpleNamespace(
                exit_code=0,
                stdout="ok",
                stderr="",
                error="",
            )

    fake_sandbox = SimpleNamespace(
        sandbox_id="sbx_789",
        commands=FakeCommands(),
    )
    sandbox = E2BRuntimeSandbox(fake_sandbox)

    result = await sandbox.run_command(
        command=("true",),
        envs={},
        timeout_seconds=5.0,
    )

    assert result.exit_code == 0
    assert result.stdout == "ok"
    assert result.stderr == ""
    assert result.error is None


@pytest.mark.asyncio
async def test_e2b_runtime_sandbox_sends_stdin_when_requested() -> None:
    class FakeHandle:
        pid = 321

        def wait(self):  # noqa: ANN201
            return SimpleNamespace(
                exit_code=0,
                stdout="ok",
                stderr="",
                error=None,
            )

    class FakeCommands:
        def __init__(self) -> None:
            self.run_calls: list[tuple[tuple[object, ...], dict[str, object]]] = []
            self.stdin_calls: list[tuple[int, str]] = []

        def run(self, *args, **kwargs):  # noqa: ANN002, ANN003
            self.run_calls.append((args, kwargs))
            return FakeHandle()

        def send_stdin(self, pid: int, data: str) -> None:
            self.stdin_calls.append((pid, data))

    fake_commands = FakeCommands()
    fake_sandbox = SimpleNamespace(
        sandbox_id="sbx_987",
        commands=fake_commands,
    )
    sandbox = E2BRuntimeSandbox(fake_sandbox)

    result = await sandbox.run_command(
        command=("node", "runner.mjs"),
        envs={"TEST": "1"},
        timeout_seconds=5.0,
        stdin_text='{"ok":true}\n',
    )

    assert result.exit_code == 0
    assert fake_commands.run_calls == [
        (
            ("node runner.mjs",),
            {
                "background": True,
                "envs": {"TEST": "1"},
                "cwd": "/workspace",
                "stdin": True,
                "timeout": 5.0,
            },
        )
    ]
    assert fake_commands.stdin_calls == [(321, '{"ok":true}\n')]


@pytest.mark.asyncio
async def test_e2b_runtime_sandbox_provider_passes_expected_create_args(
    monkeypatch,
) -> None:
    class FakeFiles:
        def __init__(self) -> None:
            self.make_dir_calls: list[str] = []

        def make_dir(self, path: str) -> bool:
            self.make_dir_calls.append(path)
            return True

    created = SimpleNamespace(sandbox_id="sbx_created", files=FakeFiles())
    create_calls: list[tuple[tuple[object, ...], dict[str, object]]] = []

    class FakeSandbox:
        @classmethod
        def create(cls, *args, **kwargs):  # noqa: ANN002, ANN003
            create_calls.append((args, kwargs))
            return created

    monkeypatch.setattr(e2b_sandbox_module, "Sandbox", FakeSandbox)

    provider = E2BRuntimeSandboxProvider(
        template="python-3-12",
        api_key="e2b_api_123",
    )
    created_runtime = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={"APP_ENV": "test"},
        metadata={"version_id": "ver_123"},
        timeout_seconds=300,
    )

    assert created_runtime.workspace_root == "/workspace"
    assert created.files.make_dir_calls == ["/bundle", "/workspace"]
    assert create_calls == [
        (
            (),
            {
                "template": "python-3-12",
                "timeout": 300,
                "lifecycle": build_default_e2b_lifecycle(),
                "metadata": {
                    "version_id": "ver_123",
                    "session_id": "sess_123",
                    "message_id": "msg_123",
                    "attempt": "1",
                },
                "envs": {"APP_ENV": "test"},
                "api_key": "e2b_api_123",
                "secure": True,
            },
        )
    ]


@pytest.mark.asyncio
async def test_default_execution_backend_control_plane_allows_missing_template(
    monkeypatch,
) -> None:
    list_calls: list[tuple[tuple[object, ...], dict[str, object]]] = []
    next_items_calls = 0

    class FakeSandbox:
        @classmethod
        def list(cls, *args, **kwargs):  # noqa: ANN002, ANN003
            list_calls.append((args, kwargs))

            class FakePaginator:
                def next_items(self_nonlocal):  # noqa: ANN001
                    nonlocal next_items_calls
                    next_items_calls += 1
                    return []

            return FakePaginator()

    monkeypatch.setattr(e2b_control_plane_module, "Sandbox", FakeSandbox)

    class FakeCredentialResolver:
        async def resolve_one(
            self,
            organization_id: str,
            name: str,
            *,
            touch_last_used: bool = True,
        ) -> StoredOrganizationCredential:
            assert organization_id == "org_123"
            assert name == "E2B_DEV_API_KEY"
            assert touch_last_used is False
            return StoredOrganizationCredential(name=name, value="e2b_api_123")

    control_plane = DefaultExecutionBackendControlPlane(
        credential_resolver=FakeCredentialResolver(),
        e2b_template=None,
    )
    request = CreateExecutionBackendRequest(
        name="Primary E2B",
        provider=ExecutionBackendProvider.E2B,
        config=E2BExecutionBackendConfig(api_key_credential_name="E2B_DEV_API_KEY"),
    )

    await control_plane.validate_create_request("org_123", request)
    control_plane.validate_publish_selection(provider=ExecutionBackendProvider.E2B)

    assert list_calls == [((), {"limit": 1, "api_key": "e2b_api_123"})]
    assert next_items_calls == 1


@pytest.mark.asyncio
async def test_execution_backend_sandbox_provider_factory_allows_missing_template() -> (
    None
):
    class FakeResolver:
        async def resolve_backend(
            self,
            execution_backend_id: str,
        ) -> ResolvedExecutionBackend:
            return ResolvedExecutionBackend(
                id=execution_backend_id,
                provider=ExecutionBackendProvider.E2B,
                config=ResolvedE2BExecutionBackendConfig(api_key="e2b_api_123"),
            )

    factory = ExecutionBackendSandboxProviderFactory(
        backend_resolver=FakeResolver(),
        e2b_template=None,
    )

    provider = await factory.get_provider("execb_123")

    assert isinstance(provider, E2BRuntimeSandboxProvider)
    assert provider._template is None
    assert provider._api_key == "e2b_api_123"
