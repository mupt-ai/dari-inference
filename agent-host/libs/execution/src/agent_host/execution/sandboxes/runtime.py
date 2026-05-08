"""Sandbox abstractions for running message attempts."""

from __future__ import annotations

import asyncio
from contextlib import suppress
import os
import signal
import socket
import tempfile
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from agent_host.domain import generate_prefixed_id

# Legacy sandbox convention for an Agent Host-managed source materialization
# path. This is not derived from the user Dockerfile and is not the canonical
# main custom-tool source root in prepared-runtime sessions.
BUNDLE_ROOT = "/bundle"
WORKSPACE_ROOT = "/workspace"
_LOCAL_PORT_LOCK = threading.Lock()
_LOCAL_RESERVED_PORTS: set[int] = set()
_LOCAL_PI_RPC_PID_FILE = (
    Path("workspace") / ".dari" / "agent-resources" / "pi-steppable-rpc" / "rpc.pid"
)


@dataclass(frozen=True, slots=True)
class SandboxCommandResult:
    """Result of a command executed inside a sandbox."""

    exit_code: int
    stdout: str
    stderr: str
    error: str | None = None


class RuntimeSandbox(Protocol):
    """Active isolated runtime for one message attempt."""

    sandbox_id: str
    backend_name: str
    bundle_root: str
    workspace_root: str

    async def run_command(
        self,
        *,
        command: Sequence[str],
        envs: dict[str, str],
        timeout_seconds: float,
        stdin_text: str | None = None,
    ) -> SandboxCommandResult: ...

    async def path_exists(self, path: str) -> bool: ...

    async def make_dir(self, path: str) -> bool: ...

    async def read_file(self, path: str) -> bytes: ...

    async def write_file(self, path: str, data: bytes | str) -> None: ...

    def get_host(self, port: int) -> str: ...

    async def pause(self) -> None: ...

    async def close(self) -> None: ...


class RuntimeSandboxProvider(Protocol):
    """Factory surface for runtime sandboxes."""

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
    ) -> RuntimeSandbox: ...

    async def connect_sandbox(
        self,
        *,
        sandbox_id: str,
        timeout_seconds: int,
    ) -> RuntimeSandbox: ...


class LocalRuntimeSandbox:
    """Local tempdir-backed sandbox used for tests and non-E2B fallback."""

    backend_name = "local"

    def __init__(
        self,
        *,
        sandbox_id: str,
        root_dir: Path,
        registry: dict[str, "LocalRuntimeSandbox"],
    ) -> None:
        self.sandbox_id = sandbox_id
        self._root_dir = root_dir
        self._bundle_dir = root_dir / "bundle"
        self._workspace_dir = root_dir / "workspace"
        self._bundle_dir.mkdir(parents=True, exist_ok=True)
        self._workspace_dir.mkdir(parents=True, exist_ok=True)
        self.bundle_root = str(self._bundle_dir)
        self.workspace_root = str(self._workspace_dir)
        self._registry = registry
        self._host_ports: dict[int, int] = {}
        self._host_ports_lock = threading.Lock()

    async def run_command(
        self,
        *,
        command: Sequence[str],
        envs: dict[str, str],
        timeout_seconds: float,
        stdin_text: str | None = None,
    ) -> SandboxCommandResult:
        process = await asyncio.create_subprocess_exec(
            *command,
            cwd=str(self._workspace_dir),
            env={**_local_sandbox_base_env(), **envs},
            stdin=(asyncio.subprocess.PIPE if stdin_text is not None else None),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(
                    None if stdin_text is None else stdin_text.encode("utf-8")
                ),
                timeout=timeout_seconds,
            )
        except asyncio.TimeoutError:
            process.kill()
            stdout, stderr = await process.communicate()
            return SandboxCommandResult(
                exit_code=124,
                stdout=stdout.decode("utf-8", errors="replace"),
                stderr=stderr.decode("utf-8", errors="replace"),
                error=f"Command timed out after {timeout_seconds} seconds.",
            )

        return SandboxCommandResult(
            exit_code=int(process.returncode or 0),
            stdout=stdout.decode("utf-8", errors="replace"),
            stderr=stderr.decode("utf-8", errors="replace"),
            error=None,
        )

    async def path_exists(self, path: str) -> bool:
        return await asyncio.to_thread(Path(path).exists)

    async def make_dir(self, path: str) -> bool:
        directory = Path(path)
        existed = directory.exists()
        await asyncio.to_thread(directory.mkdir, parents=True, exist_ok=True)
        return not existed

    async def read_file(self, path: str) -> bytes:
        return await asyncio.to_thread(Path(path).read_bytes)

    async def write_file(self, path: str, data: bytes | str) -> None:
        file_path = Path(path)
        await asyncio.to_thread(file_path.parent.mkdir, parents=True, exist_ok=True)
        if isinstance(data, str):
            await asyncio.to_thread(file_path.write_text, data, "utf-8")
            return
        await asyncio.to_thread(file_path.write_bytes, data)

    def get_host(self, port: int) -> str:
        with self._host_ports_lock:
            host_port = self._host_ports.get(port)
            if host_port is None:
                host_port = _reserve_local_port()
                self._host_ports[port] = host_port
        return f"localhost:{host_port}"

    async def close(self) -> None:
        self._registry.pop(self.sandbox_id, None)
        try:
            await asyncio.to_thread(
                _stop_local_process_from_pid_file,
                self._root_dir / _LOCAL_PI_RPC_PID_FILE,
            )
            await asyncio.to_thread(_cleanup_local_root, self._root_dir)
        finally:
            self._release_host_ports()

    async def pause(self) -> None:
        return None

    def _release_host_ports(self) -> None:
        with self._host_ports_lock:
            host_ports = tuple(self._host_ports.values())
            self._host_ports.clear()
        with _LOCAL_PORT_LOCK:
            for host_port in host_ports:
                _LOCAL_RESERVED_PORTS.discard(host_port)


class LocalRuntimeSandboxProvider:
    """Create local tempdir-backed sandboxes."""

    def __init__(self) -> None:
        self._sandboxes: dict[str, LocalRuntimeSandbox] = {}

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
    ) -> RuntimeSandbox:
        del (
            session_id,
            message_id,
            attempt,
            envs,
            metadata,
            timeout_seconds,
            internet_access,
        )
        sandbox_id = generate_prefixed_id("sandbox")
        root_dir = Path(tempfile.mkdtemp(prefix=f"{sandbox_id}-"))
        sandbox = LocalRuntimeSandbox(
            sandbox_id=sandbox_id,
            root_dir=root_dir,
            registry=self._sandboxes,
        )
        self._sandboxes[sandbox_id] = sandbox
        return sandbox

    async def connect_sandbox(
        self,
        *,
        sandbox_id: str,
        timeout_seconds: int,
    ) -> RuntimeSandbox:
        del timeout_seconds
        sandbox = self._sandboxes.get(sandbox_id)
        if sandbox is None:
            raise RuntimeError(f"Unknown local sandbox {sandbox_id!r}.")
        return sandbox


def _cleanup_local_root(root_dir: Path) -> None:
    for child in sorted(root_dir.rglob("*"), reverse=True):
        if child.is_file() or child.is_symlink():
            child.unlink(missing_ok=True)
        elif child.is_dir():
            child.rmdir()
    root_dir.rmdir()


def _stop_local_process_from_pid_file(pid_path: Path) -> None:
    try:
        pid = int(pid_path.read_text(encoding="utf-8").strip())
    except (FileNotFoundError, OSError, ValueError):
        return
    if pid <= 0:
        return

    with suppress(ProcessLookupError, PermissionError):
        os.kill(pid, signal.SIGTERM)
    if not _process_exited(pid, timeout_seconds=2.0):
        with suppress(ProcessLookupError, PermissionError):
            os.kill(pid, signal.SIGKILL)
    with suppress(OSError):
        pid_path.unlink(missing_ok=True)


def _process_exited(pid: int, *, timeout_seconds: float) -> bool:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except (ProcessLookupError, PermissionError):
            return True
        time.sleep(0.05)
    return False


def _reserve_local_port() -> int:
    for _ in range(100):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            host_port = int(sock.getsockname()[1])
        with _LOCAL_PORT_LOCK:
            if host_port not in _LOCAL_RESERVED_PORTS:
                _LOCAL_RESERVED_PORTS.add(host_port)
                return host_port
    raise RuntimeError("Could not reserve a local sandbox host port.")


def _local_sandbox_base_env() -> dict[str, str]:
    allowed_keys = (
        "HOME",
        "LANG",
        "LC_ALL",
        "PATH",
        "PYTHONHOME",
        "PYTHONPATH",
    )
    return {key: value for key, value in os.environ.items() if key in allowed_keys}
