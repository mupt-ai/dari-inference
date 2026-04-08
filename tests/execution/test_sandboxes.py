from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest
from e2b.sandbox.commands.command_handle import CommandExitException

from agent_host.execution import (
    E2BRuntimeSandboxProvider,
    LocalRuntimeSandboxProvider,
)
from agent_host.execution.sandboxes import E2BRuntimeSandbox


@pytest.mark.asyncio
async def test_local_runtime_sandbox_runs_commands_inside_workspace() -> None:
    provider = LocalRuntimeSandboxProvider()
    sandbox = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=60,
    )
    try:
        result = await sandbox.run_command(
            command=(
                sys.executable,
                "-c",
                "from pathlib import Path; import os; print(Path.cwd().name); print(os.environ['TEST_VALUE'])",
            ),
            envs={"TEST_VALUE": "ok"},
            timeout_seconds=5.0,
        )

        assert result.exit_code == 0
        assert result.stdout.splitlines() == ["workspace", "ok"]
    finally:
        await sandbox.close()


@pytest.mark.asyncio
async def test_local_runtime_sandbox_returns_timeout_result() -> None:
    provider = LocalRuntimeSandboxProvider()
    sandbox = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=60,
    )
    try:
        result = await sandbox.run_command(
            command=(sys.executable, "-c", "import time; time.sleep(0.2)"),
            envs={},
            timeout_seconds=0.01,
        )

        assert result.exit_code == 124
        assert "timed out" in (result.error or "").lower()
    finally:
        await sandbox.close()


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
        allow_internet_access=False,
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
                "secure": True,
                "allow_internet_access": False,
            },
        )
    ]
