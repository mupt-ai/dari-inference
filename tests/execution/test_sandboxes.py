from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest
from e2b.sandbox.commands.command_handle import CommandExitException

from agent_host.execution import E2BRuntimeSandboxProvider
from agent_host.execution.sandboxes import E2BRuntimeSandbox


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

    monkeypatch.setitem(sys.modules, "e2b", SimpleNamespace(Sandbox=FakeSandbox))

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
    assert created.files.make_dir_calls == ["/workspace"]
    assert create_calls == [
        (
            (),
            {
                "template": "python-3-12",
                "timeout": 300,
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
