"""Sandbox abstractions for running message attempts."""

from __future__ import annotations

import asyncio
import os
import tempfile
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
        return f"localhost:{port}"

    async def close(self) -> None:
        self._registry.pop(self.sandbox_id, None)
        await asyncio.to_thread(_cleanup_local_root, self._root_dir)

    async def pause(self) -> None:
        return None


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
    ) -> RuntimeSandbox:
        del session_id, message_id, attempt, envs, metadata, timeout_seconds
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
