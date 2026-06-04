from __future__ import annotations

from contextlib import suppress
import io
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
import agent_host.execution.pi.steppable_runtime as steppable_runtime_module
import agent_host.execution.sandboxes.runtime as sandbox_runtime_module
from agent_host.execution.pi.steppable_runtime import (
    PiSandboxRpcRuntime,
    _build_steppable_config,
    _post_rpc_request,
    _rpc_server_host,
    _rpc_server_listen_port,
)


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
async def test_local_runtime_sandbox_timeout_and_unknown_connect() -> None:
    provider = LocalRuntimeSandboxProvider()
    sandbox = await provider.create_sandbox(
        session_id="sess_1",
        message_id="msg_1",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=30,
    )
    try:
        result = await sandbox.run_command(
            command=("sh", "-c", "sleep 1"),
            envs={},
            timeout_seconds=0.01,
        )
    finally:
        await sandbox.close()

    assert result.exit_code == 124
    assert "timed out" in (result.error or "")
    with pytest.raises(RuntimeError, match="Unknown local sandbox"):
        await provider.connect_sandbox(
            sandbox_id="sandbox_missing",
            timeout_seconds=30,
        )


def test_local_runtime_pid_and_port_edge_helpers(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    zero_pid = tmp_path / "zero.pid"
    zero_pid.write_text("0", encoding="utf-8")

    kill_calls: list[tuple[int, int]] = []

    def fake_kill(pid: int, sig: int) -> None:
        kill_calls.append((pid, sig))

    monkeypatch.setattr(sandbox_runtime_module.os, "kill", fake_kill)
    sandbox_runtime_module._stop_local_process_from_pid_file(zero_pid)
    assert kill_calls == []

    pid_file = tmp_path / "running.pid"
    pid_file.write_text("23456", encoding="utf-8")
    monkeypatch.setattr(
        sandbox_runtime_module,
        "_process_exited",
        lambda pid, *, timeout_seconds: False,
    )
    sandbox_runtime_module._stop_local_process_from_pid_file(pid_file)
    assert kill_calls == [
        (23456, signal.SIGTERM),
        (23456, signal.SIGKILL),
    ]
    assert not pid_file.exists()

    monkeypatch.setattr(sandbox_runtime_module.time, "monotonic", lambda: 1.0)
    assert sandbox_runtime_module._process_exited(999, timeout_seconds=0) is False


def test_local_runtime_port_reservation_exhaustion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeSocket:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback) -> None:
            return None

        def bind(self, address) -> None:  # noqa: ANN001
            return None

        def getsockname(self):
            return ("127.0.0.1", 45678)

    sandbox_runtime_module._LOCAL_RESERVED_PORTS.add(45678)
    monkeypatch.setattr(
        sandbox_runtime_module.socket,
        "socket",
        lambda *args, **kwargs: FakeSocket(),
    )
    try:
        with pytest.raises(RuntimeError, match="Could not reserve"):
            sandbox_runtime_module._reserve_local_port()
    finally:
        sandbox_runtime_module._LOCAL_RESERVED_PORTS.discard(45678)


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


@pytest.mark.asyncio
async def test_pi_rpc_runtime_installs_assets_and_reports_start_failure() -> None:
    sandbox = _RecordingLocalSandbox(host="localhost:54321")
    runtime = PiSandboxRpcRuntime()

    await runtime.install(sandbox)

    assert sandbox.created_dirs == ["/workspace/.dari/agent-resources/pi-steppable-rpc"]
    assert {Path(path).name: contents for path, contents in sandbox.writes}.keys() == {
        "server.cjs",
        "http_server.cjs",
        "start.sh",
    }
    assert all(contents for _, contents in sandbox.writes)

    sandbox.command_result = SandboxCommandResult(
        exit_code=1,
        stdout="stdout failure",
        stderr="stderr failure",
    )
    with pytest.raises(RuntimeError, match="stderr failure"):
        await runtime.ensure_started(
            sandbox,
            runtime_environment={},
            prepared=_build_prepared(),
        )


@pytest.mark.asyncio
async def test_pi_rpc_runtime_request_validates_decoded_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = PiSandboxRpcRuntime(timeout_seconds=7)
    sandbox = _RecordingLocalSandbox(host="localhost:54321")
    calls: list[tuple[object, dict[str, object], int]] = []
    responses: list[object] = [{"success": True}, ["not", "object"], {"success": False}]

    async def fake_to_thread(func, sandbox_arg, payload, timeout_seconds):
        calls.append((sandbox_arg, payload, timeout_seconds))
        assert func is steppable_runtime_module._post_rpc_request
        return responses.pop(0)

    monkeypatch.setattr(steppable_runtime_module.asyncio, "to_thread", fake_to_thread)

    assert await runtime.request(sandbox, {"type": "advance"}) == {"success": True}
    with pytest.raises(RuntimeError, match="response must be an object"):
        await runtime.request(sandbox, {"type": "advance"})
    with pytest.raises(RuntimeError, match="Pi steppable RPC failed"):
        await runtime.request(sandbox, {"type": "advance"})
    assert calls[0][0] is sandbox
    assert calls[0][1]["type"] == "advance"
    assert isinstance(calls[0][1]["id"], str)
    assert calls[0][2] == 7


def test_post_rpc_request_builds_http_request_and_maps_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sandbox = _RecordingLocalSandbox(host="localhost:54321")
    sandbox._dari_pi_rpc_token = "secret"
    requests = []

    class Response:
        def __init__(self, payload: bytes) -> None:
            self.payload = payload

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback) -> None:
            return None

        def read(self) -> bytes:
            return self.payload

    def fake_urlopen(request, *, timeout: int):
        requests.append((request, timeout))
        return Response(b'{"success":true}')

    monkeypatch.setattr(
        steppable_runtime_module.urllib_request, "urlopen", fake_urlopen
    )

    assert _post_rpc_request(sandbox, {"type": "advance"}, 9) == {"success": True}
    request, timeout = requests[0]
    assert request.full_url == "http://localhost:54321/rpc"
    assert request.get_header("Authorization") == "Bearer secret"
    assert timeout == 9

    sandbox = _RecordingLocalSandbox(host="example.test")
    requests.clear()
    assert _post_rpc_request(sandbox, {"type": "advance"}, 9) == {"success": True}
    assert requests[0][0].full_url == "https://example.test/rpc"

    monkeypatch.setattr(
        steppable_runtime_module.urllib_request,
        "urlopen",
        lambda request, *, timeout: Response(b'["not", "object"]'),
    )
    with pytest.raises(RuntimeError, match="HTTP response must be an object"):
        _post_rpc_request(sandbox, {"type": "advance"}, 9)

    def raise_http_error(request, *, timeout: int):
        del request, timeout
        raise steppable_runtime_module.urllib_error.HTTPError(
            "http://localhost/rpc",
            418,
            "teapot",
            {},
            io.BytesIO(b"short and stout"),
        )

    monkeypatch.setattr(
        steppable_runtime_module.urllib_request,
        "urlopen",
        raise_http_error,
    )
    with pytest.raises(RuntimeError, match="418: short and stout"):
        _post_rpc_request(sandbox, {"type": "advance"}, 9)

    def raise_url_error(request, *, timeout: int):
        del request, timeout
        raise steppable_runtime_module.urllib_error.URLError("offline")

    monkeypatch.setattr(
        steppable_runtime_module.urllib_request,
        "urlopen",
        raise_url_error,
    )
    with pytest.raises(RuntimeError, match="HTTP request failed"):
        _post_rpc_request(sandbox, {"type": "advance"}, 9)


def test_pi_rpc_host_and_config_helpers() -> None:
    assert _rpc_server_host(_RecordingLocalSandbox(host="localhost:5000")) == (
        "localhost:5000"
    )
    with pytest.raises(RuntimeError, match="does not expose HTTP port hosts"):
        _rpc_server_host(object())
    assert (
        _rpc_server_listen_port(_RecordingLocalSandbox(host="localhost:5000")) == 5000
    )
    assert _rpc_server_listen_port(_RecordingRemoteSandbox()) == 8765
    with pytest.raises(RuntimeError, match="did not include a port"):
        _rpc_server_listen_port(_RecordingLocalSandbox(host="localhost"))
    with pytest.raises(RuntimeError, match="port was not numeric"):
        _rpc_server_listen_port(_RecordingLocalSandbox(host="localhost:not-a-port"))

    config = _build_steppable_config(
        PreparedSessionExecution(
            session_id="sess_123",
            message_id="msg_123",
            attempt=1,
            version_id="ver_123",
            harness_kind="pi",
            harness_protocol="dari-runtime-v1",
            message_parts=[],
            version_runtime_metadata_json={
                "agent_host": {
                    "managed_resources": {
                        "system_prompt": "system",
                        "agents_md": "agents",
                        "tool_profile": {"builtin_tools": ["read"]},
                    }
                }
            },
            llm_config_json={"model": "gpt-5.5"},
        ),
        workspace_root="/workspace",
    )
    assert config["systemPrompt"] == "system"
    assert config["agentsMd"] == "agents"
    assert config["builtinTools"] == ["read"]
    assert config["llmConfig"] == {"model": "gpt-5.5"}
    assert config["extensionDirectory"] == (
        "/workspace/.dari/agent-resources/extensions"
    )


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
        self.created_dirs: list[str] = []
        self.writes: list[tuple[str, str]] = []
        self.command_result = SandboxCommandResult(exit_code=0, stdout="", stderr="")

    def get_host(self, port: int) -> str:
        self.host_calls.append(port)
        return self._host

    async def make_dir(self, path: str) -> None:
        self.created_dirs.append(path)

    async def write_file(self, path: str, contents: str) -> None:
        self.writes.append((path, contents))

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
        return self.command_result


class _RecordingRemoteSandbox:
    backend_name = "e2b"

    def get_host(self, port: int) -> str:
        del port
        return "example.test"


def _build_prepared() -> PreparedSessionExecution:
    return PreparedSessionExecution(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        version_id="ver_123",
        harness_kind="pi",
        harness_protocol="dari-runtime-v1",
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
