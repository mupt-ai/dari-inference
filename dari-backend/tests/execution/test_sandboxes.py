from __future__ import annotations

from types import SimpleNamespace

import pytest
from e2b.exceptions import NotFoundException
from e2b.sandbox.commands.command_handle import CommandExitException

import agent_host.execution.sandboxes.e2b as e2b_pkg
from agent_host.execution import E2BRuntimeSandboxProvider
from agent_host.execution.sandboxes.e2b import (
    E2BRuntimeSandbox,
    build_default_e2b_lifecycle,
)
from agent_host.execution.sandboxes.e2b import sandbox as e2b_sandbox_module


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
async def test_e2b_runtime_sandbox_returns_successful_command_output() -> None:
    class FakeCommands:
        def __init__(self) -> None:
            self.calls: list[tuple[str, dict]] = []

        def run(self, command, **kwargs):  # noqa: ANN001
            self.calls.append((command, kwargs))
            return SimpleNamespace(
                exit_code=0,
                stdout="hello\n",
                stderr="",
                error=None,
            )

    commands = FakeCommands()
    fake_sandbox = SimpleNamespace(
        sandbox_id="sbx_abc",
        commands=commands,
    )
    sandbox = E2BRuntimeSandbox(fake_sandbox)

    result = await sandbox.run_command(
        command=("echo", "hello"),
        envs={"FOO": "bar"},
        timeout_seconds=3.5,
    )

    assert result.exit_code == 0
    assert result.stdout == "hello\n"
    assert result.stderr == ""
    assert result.error is None
    assert commands.calls == [
        (
            "echo hello",
            {
                "envs": {"FOO": "bar"},
                "cwd": sandbox.workspace_root,
                "timeout": 3.5,
            },
        )
    ]


@pytest.mark.asyncio
async def test_e2b_runtime_sandbox_streams_stdin_via_background_command() -> None:
    send_stdin_calls: list[tuple[int, str]] = []
    close_stdin_calls: list[int] = []
    handle = SimpleNamespace(
        pid=42,
        wait=lambda: SimpleNamespace(
            exit_code=0,
            stdout="",
            stderr="",
            error=None,
        ),
    )

    class FakeCommands:
        def __init__(self) -> None:
            self._rpc = SimpleNamespace(
                close_stdin=lambda request: close_stdin_calls.append(
                    request.process.pid
                )
            )

        def run(self, command, **kwargs):  # noqa: ANN001, ANN002
            assert kwargs["background"] is True
            assert kwargs["stdin"] is True
            return handle

        def send_stdin(self, pid: int, text: str) -> None:
            send_stdin_calls.append((pid, text))

    fake_sandbox = SimpleNamespace(
        sandbox_id="sbx_stdin",
        commands=FakeCommands(),
    )
    sandbox = E2BRuntimeSandbox(fake_sandbox)

    result = await sandbox.run_command(
        command=("bash", "-c", "cat"),
        envs={},
        timeout_seconds=2.0,
        stdin_text="hello\n",
    )

    assert send_stdin_calls == [(42, "hello\n")]
    assert close_stdin_calls == [42]
    assert result.exit_code == 0


@pytest.mark.asyncio
async def test_e2b_runtime_sandbox_waits_for_real_process_result_when_stdin_race_hits_not_found() -> (
    None
):
    close_stdin_calls: list[int] = []
    handle = SimpleNamespace(
        pid=424,
        wait=lambda: SimpleNamespace(
            exit_code=1,
            stdout="",
            stderr="runner crashed\n",
            error="startup failed",
        ),
    )

    class FakeCommands:
        def __init__(self) -> None:
            self._rpc = SimpleNamespace(
                close_stdin=lambda request: close_stdin_calls.append(
                    request.process.pid
                )
            )

        def run(self, command, **kwargs):  # noqa: ANN001, ANN002
            return handle

        def send_stdin(self, pid: int, text: str) -> None:
            raise NotFoundException(f"process with pid {pid} not found")

    fake_sandbox = SimpleNamespace(
        sandbox_id="sbx_not_found",
        commands=FakeCommands(),
    )
    sandbox = E2BRuntimeSandbox(fake_sandbox)

    result = await sandbox.run_command(
        command=("python", "-c", "raise SystemExit(1)"),
        envs={},
        timeout_seconds=2.0,
        stdin_text='{"hello":"world"}',
    )

    assert result.exit_code == 1
    assert result.stderr == "runner crashed\n"
    assert result.error == "startup failed"
    assert close_stdin_calls == [424]


@pytest.mark.asyncio
async def test_e2b_runtime_sandbox_provider_creates_with_template(monkeypatch) -> None:
    create_calls: list[dict] = []
    make_dir_calls: list[str] = []

    class FakeFiles:
        def make_dir(self, path: str) -> bool:
            make_dir_calls.append(path)
            return True

    class FakeSandbox:
        sandbox_id = "sbx_new"
        files = FakeFiles()

        @classmethod
        def create(cls, **kwargs):  # noqa: ANN003
            create_calls.append(kwargs)
            return cls()

    monkeypatch.setattr(e2b_sandbox_module, "Sandbox", FakeSandbox)

    provider = E2BRuntimeSandboxProvider(
        template="my-template",
        api_key="e2b_api_123",
    )

    sandbox = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={"FOO": "bar"},
        metadata={"version_id": "ver_123"},
        timeout_seconds=30,
    )

    assert isinstance(sandbox, E2BRuntimeSandbox)
    assert create_calls == [
        {
            "template": "my-template",
            "timeout": 30,
            "lifecycle": build_default_e2b_lifecycle(),
            "metadata": {
                "version_id": "ver_123",
                "session_id": "sess_123",
                "message_id": "msg_123",
                "attempt": "1",
            },
            "envs": {"FOO": "bar"},
            "api_key": "e2b_api_123",
            "secure": True,
            "allow_internet_access": False,
        }
    ]
    assert make_dir_calls == [sandbox.workspace_root]


@pytest.mark.asyncio
async def test_e2b_runtime_sandbox_file_host_and_lifecycle_methods() -> None:
    class FakeFiles:
        def __init__(self) -> None:
            self.writes: list[tuple[str, bytes | str]] = []

        def exists(self, path: str) -> bool:
            return path == "/workspace/ready.txt"

        def make_dir(self, path: str) -> bool:
            return path == "/workspace/inputs"

        def read(self, path: str, mode: str) -> bytes:
            assert (path, mode) == ("/workspace/ready.txt", "bytes")
            return b"ready"

        def write(self, path: str, data: bytes | str) -> None:
            self.writes.append((path, data))

    class FakeSdkSandbox:
        sandbox_id = "sbx_files"

        def __init__(self) -> None:
            self.files = FakeFiles()
            self.kill_calls = 0
            self.pause_calls = 0

        def get_host(self, port: int) -> str:
            return f"sbx-files-{port}.example.test"

        def kill(self) -> None:
            self.kill_calls += 1
            raise RuntimeError("already closed")

        def pause(self) -> None:
            self.pause_calls += 1

    sdk_sandbox = FakeSdkSandbox()
    sandbox = E2BRuntimeSandbox(sdk_sandbox)

    assert await sandbox.path_exists("/workspace/ready.txt") is True
    assert await sandbox.make_dir("/workspace/inputs") is True
    assert await sandbox.read_file("/workspace/ready.txt") == b"ready"
    await sandbox.write_file("/workspace/out.txt", b"contents")
    assert sandbox.get_host(8080) == "sbx-files-8080.example.test"
    await sandbox.close()
    await sandbox.pause()

    assert sdk_sandbox.files.writes == [("/workspace/out.txt", b"contents")]
    assert sdk_sandbox.kill_calls == 1
    assert sdk_sandbox.pause_calls == 1


@pytest.mark.asyncio
async def test_e2b_runtime_sandbox_reraises_unexpected_stdin_errors() -> None:
    handle = SimpleNamespace(pid=99)

    class FakeCommands:
        def run(self, command, **kwargs):  # noqa: ANN001, ANN002
            return handle

        def send_stdin(self, pid: int, text: str) -> None:
            del pid, text
            raise RuntimeError("stdin failed")

    sandbox = E2BRuntimeSandbox(
        SimpleNamespace(sandbox_id="sbx_stdin_error", commands=FakeCommands())
    )

    with pytest.raises(RuntimeError, match="stdin failed"):
        await sandbox.run_command(
            command=("bash", "-c", "cat"),
            envs={},
            timeout_seconds=2.0,
            stdin_text="payload",
        )


def test_e2b_runtime_sandbox_close_stdin_variants() -> None:
    direct_calls: list[int] = []
    sandbox = E2BRuntimeSandbox(
        SimpleNamespace(
            sandbox_id="sbx_direct_close",
            commands=SimpleNamespace(close_stdin=direct_calls.append),
        )
    )
    sandbox._close_command_stdin(123)
    assert direct_calls == [123]

    no_rpc_sandbox = E2BRuntimeSandbox(
        SimpleNamespace(sandbox_id="sbx_no_rpc", commands=SimpleNamespace())
    )
    no_rpc_sandbox._close_command_stdin(456)

    failing_sandbox = E2BRuntimeSandbox(
        SimpleNamespace(
            sandbox_id="sbx_close_failure",
            commands=SimpleNamespace(
                close_stdin=lambda pid: (_ for _ in ()).throw(
                    RuntimeError(f"close failed for {pid}")
                )
            ),
        )
    )
    with pytest.raises(RuntimeError, match="close failed for 789"):
        failing_sandbox._close_command_stdin(789)


@pytest.mark.asyncio
async def test_e2b_runtime_sandbox_provider_connects_existing_sandbox(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connect_calls: list[tuple[str, dict[str, object]]] = []

    class FakeSandbox:
        sandbox_id = "sbx_connected"

        @classmethod
        def connect(cls, sandbox_id: str, **kwargs: object):
            connect_calls.append((sandbox_id, kwargs))
            return cls()

    monkeypatch.setattr(e2b_sandbox_module, "Sandbox", FakeSandbox)

    provider = E2BRuntimeSandboxProvider(api_key="e2b_api_123")
    sandbox = await provider.connect_sandbox(
        sandbox_id="sbx_existing",
        timeout_seconds=45,
    )

    assert isinstance(sandbox, E2BRuntimeSandbox)
    assert sandbox.sandbox_id == "sbx_connected"
    assert connect_calls == [
        ("sbx_existing", {"api_key": "e2b_api_123", "timeout": 45})
    ]


def test_e2b_package_lazy_exports_and_unknown_attribute() -> None:
    assert e2b_pkg.__getattr__("ResolvedE2BExecutionBackendConfig").__name__ == (
        "ResolvedE2BExecutionBackendConfig"
    )
    assert e2b_pkg.__getattr__("E2BSessionSandboxBackend").__name__ == (
        "E2BSessionSandboxBackend"
    )
    with pytest.raises(AttributeError, match="missing"):
        e2b_pkg.__getattr__("missing")
