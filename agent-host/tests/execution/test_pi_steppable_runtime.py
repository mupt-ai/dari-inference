from __future__ import annotations

from contextlib import suppress
from importlib import resources
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import textwrap
import time

import pytest

from agent_host.contracts import PreparedSessionExecution
from agent_host.execution import LocalRuntimeSandboxProvider, SandboxCommandResult
import agent_host.execution.sandboxes.runtime as sandbox_runtime_module
from agent_host.execution.pi.steppable_runtime import PiSandboxRpcRuntime


@pytest.mark.asyncio
async def test_local_runtime_sandbox_maps_requested_ports_to_unique_host_ports() -> (
    None
):
    provider = LocalRuntimeSandboxProvider()
    first = await provider.create_sandbox(
        session_id="sess_1",
        message_id="msg_1",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=30,
    )
    second = await provider.create_sandbox(
        session_id="sess_2",
        message_id="msg_2",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=30,
    )

    try:
        first_host = first.get_host(8765)
        second_host = second.get_host(8765)

        assert first_host.startswith("localhost:")
        assert second_host.startswith("localhost:")
        assert first_host == first.get_host(8765)
        assert first_host != second_host
    finally:
        await first.close()
        await second.close()


@pytest.mark.asyncio
async def test_local_runtime_sandbox_close_stops_recorded_rpc_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[int, int]] = []

    def fake_kill(pid: int, sig: int) -> None:
        calls.append((pid, sig))
        if sig == 0:
            raise ProcessLookupError

    monkeypatch.setattr(sandbox_runtime_module.os, "kill", fake_kill)
    provider = LocalRuntimeSandboxProvider()
    sandbox = await provider.create_sandbox(
        session_id="sess_1",
        message_id="msg_1",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=30,
    )
    await sandbox.write_file(
        str(
            Path(sandbox.workspace_root)
            / ".dari/agent-resources/pi-steppable-rpc/rpc.pid"
        ),
        "12345",
    )

    await sandbox.close()

    assert calls == [(12345, signal.SIGTERM), (12345, 0)]


@pytest.mark.asyncio
async def test_pi_rpc_runtime_starts_local_server_on_mapped_host_port() -> None:
    sandbox = _RecordingLocalSandbox(host="localhost:54321")
    runtime = PiSandboxRpcRuntime()

    await runtime.ensure_started(
        sandbox,
        runtime_environment={},
        prepared=_build_prepared(),
    )

    assert sandbox.host_calls == [8765]
    assert sandbox.envs["DARI_PI_RPC_PORT"] == "54321"
    assert sandbox.command[-1] == "54321"


def test_steppable_start_waits_for_health_before_returning(tmp_path: Path) -> None:
    if shutil.which("node") is None:
        pytest.skip("node is required to run the steppable starter")

    starter_path = resources.files("agent_host.execution.pi").joinpath(
        "runtime_assets",
        "steppable_start.sh",
    )
    http_server_path = tmp_path / "delayed_http_server.cjs"
    http_server_path.write_text(
        textwrap.dedent(
            """
            const http = require("node:http");
            const [, , portArg] = process.argv;
            const port = Number(portArg);
            let server;
            const timer = setTimeout(() => {
              server = http.createServer((req, res) => {
                if (req.method === "GET" && req.url === "/health") {
                  res.writeHead(200, { "content-type": "application/json" });
                  res.end('{"ok":true}');
                  return;
                }
                res.writeHead(404);
                res.end();
              });
              server.listen(port, "127.0.0.1");
            }, 650);
            process.on("SIGTERM", () => {
              clearTimeout(timer);
              if (!server) {
                process.exit(0);
              }
              server.close(() => process.exit(0));
            });
            setInterval(() => {}, 1000);
            """
        ),
        encoding="utf-8",
    )
    pid_path = tmp_path / "rpc.pid"
    port = _free_port()
    started_at = time.monotonic()

    try:
        result = subprocess.run(
            [
                "bash",
                str(starter_path),
                str(tmp_path / "rpc"),
                str(pid_path),
                str(http_server_path),
                str(tmp_path / "stdio_server.cjs"),
                str(port),
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        elapsed = time.monotonic() - started_at

        assert result.returncode == 0, result.stderr
        assert elapsed >= 0.5
    finally:
        _stop_pid(pid_path)


class _RecordingLocalSandbox:
    backend_name = "local"
    workspace_root = "/workspace"

    def __init__(self, *, host: str) -> None:
        self._host = host
        self.host_calls: list[int] = []
        self.command: tuple[str, ...] = ()
        self.envs: dict[str, str] = {}

    def get_host(self, port: int) -> str:
        self.host_calls.append(port)
        return self._host

    async def run_command(
        self,
        *,
        command: tuple[str, ...],
        envs: dict[str, str],
        timeout_seconds: float,
        stdin_text: str | None = None,
    ) -> SandboxCommandResult:
        del timeout_seconds, stdin_text
        self.command = command
        self.envs = envs
        return SandboxCommandResult(exit_code=0, stdout="", stderr="")


def _build_prepared() -> PreparedSessionExecution:
    return PreparedSessionExecution(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        version_id="ver_123",
        message_parts=[{"type": "text", "text": "hello"}],
        version_runtime_metadata_json=None,
    )


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _stop_pid(pid_path: Path) -> None:
    if not pid_path.exists():
        return
    with suppress(ValueError):
        pid = int(pid_path.read_text(encoding="utf-8").strip())
        with suppress(ProcessLookupError):
            os.kill(pid, signal.SIGTERM)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.05)
        with suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)
