"""Sandbox abstractions for running message attempts."""

from __future__ import annotations

import asyncio
import os
import shlex
import tempfile
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal, Protocol

from agent_host.domain import generate_prefixed_id

WORKSPACE_ROOT = "/workspace"


@dataclass(frozen=True, slots=True)
class WorkspaceEntry:
    """One file or directory in a sandbox workspace."""

    path: str
    name: str
    entry_type: Literal["file", "directory"]
    size_bytes: int | None = None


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
    workspace_root: str

    async def write_file(self, path: str, data: bytes) -> None: ...

    async def read_file(self, path: str) -> bytes: ...

    async def list_directory(self, path: str = "") -> list[WorkspaceEntry]: ...

    async def list_tree(self, path: str = "") -> list[WorkspaceEntry]: ...

    async def run_command(
        self,
        *,
        command: Sequence[str],
        envs: dict[str, str],
        timeout_seconds: float,
    ) -> SandboxCommandResult: ...

    async def close(self) -> None: ...


class RuntimeSandboxProvider(Protocol):
    """Factory and lookup surface for runtime sandboxes."""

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
        timeout_seconds: int | None = None,
    ) -> RuntimeSandbox | None: ...


class LocalRuntimeSandbox:
    """Local tempdir-backed sandbox used for tests and non-E2B fallback."""

    backend_name = "local"
    workspace_root = WORKSPACE_ROOT

    def __init__(
        self,
        *,
        sandbox_id: str,
        root_dir: Path,
        registry: dict[str, "LocalRuntimeSandbox"],
    ) -> None:
        self.sandbox_id = sandbox_id
        self._root_dir = root_dir
        self._workspace_dir = root_dir / "workspace"
        self._workspace_dir.mkdir(parents=True, exist_ok=True)
        self._workspace_dir_resolved = self._workspace_dir.resolve()
        self._registry = registry

    async def write_file(self, path: str, data: bytes) -> None:
        relative_path = _normalize_workspace_path(path)
        target = self._workspace_dir / relative_path
        _ensure_local_path_within_workspace(target, self._workspace_dir_resolved)
        await asyncio.to_thread(target.parent.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(target.write_bytes, data)

    async def read_file(self, path: str) -> bytes:
        relative_path = _normalize_workspace_path(path)
        target = self._workspace_dir / relative_path
        _ensure_local_path_within_workspace(target, self._workspace_dir_resolved)
        return await asyncio.to_thread(target.read_bytes)

    async def list_directory(self, path: str = "") -> list[WorkspaceEntry]:
        relative_path = _normalize_workspace_path(path)
        target = self._workspace_dir / relative_path
        _ensure_local_path_within_workspace(target, self._workspace_dir_resolved)
        if not target.exists():
            raise FileNotFoundError(relative_path)
        if not target.is_dir():
            raise NotADirectoryError(relative_path)
        entries = await asyncio.to_thread(
            lambda: sorted(target.iterdir(), key=lambda item: item.name)
        )
        normalized_entries: list[WorkspaceEntry] = []
        for entry in entries:
            _ensure_local_path_within_workspace(entry, self._workspace_dir_resolved)
            normalized_entries.append(
                WorkspaceEntry(
                    path=_to_workspace_relative(entry.relative_to(self._workspace_dir)),
                    name=entry.name,
                    entry_type="directory" if entry.is_dir() else "file",
                    size_bytes=None if entry.is_dir() else int(entry.stat().st_size),
                )
            )
        return normalized_entries

    async def list_tree(self, path: str = "") -> list[WorkspaceEntry]:
        relative_path = _normalize_workspace_path(path)
        target = self._workspace_dir / relative_path
        _ensure_local_path_within_workspace(target, self._workspace_dir_resolved)
        if not target.exists():
            raise FileNotFoundError(relative_path)

        def _walk() -> list[WorkspaceEntry]:
            results: list[WorkspaceEntry] = []
            for entry in sorted(target.rglob("*"), key=lambda item: str(item)):
                _ensure_local_path_within_workspace(entry, self._workspace_dir_resolved)
                results.append(
                    WorkspaceEntry(
                        path=_to_workspace_relative(
                            entry.relative_to(self._workspace_dir)
                        ),
                        name=entry.name,
                        entry_type="directory" if entry.is_dir() else "file",
                        size_bytes=None
                        if entry.is_dir()
                        else int(entry.stat().st_size),
                    )
                )
            return results

        return await asyncio.to_thread(_walk)

    async def run_command(
        self,
        *,
        command: Sequence[str],
        envs: dict[str, str],
        timeout_seconds: float,
    ) -> SandboxCommandResult:
        process = await asyncio.create_subprocess_exec(
            *command,
            cwd=str(self._workspace_dir),
            env={**_local_sandbox_base_env(), **envs},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout_chunks: list[bytes] = []
        stderr_chunks: list[bytes] = []

        async def _collect(stream, sink: list[bytes]) -> None:  # noqa: ANN001
            if stream is None:
                return
            while True:
                chunk = await stream.read(4096)
                if not chunk:
                    break
                sink.append(chunk)

        try:
            await asyncio.wait_for(
                asyncio.gather(
                    _collect(process.stdout, stdout_chunks),
                    _collect(process.stderr, stderr_chunks),
                    process.wait(),
                ),
                timeout=timeout_seconds,
            )
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            return SandboxCommandResult(
                exit_code=124,
                stdout=b"".join(stdout_chunks).decode("utf-8", errors="replace"),
                stderr=b"".join(stderr_chunks).decode("utf-8", errors="replace"),
                error=f"Command timed out after {timeout_seconds} seconds.",
            )

        return SandboxCommandResult(
            exit_code=int(process.returncode or 0),
            stdout=b"".join(stdout_chunks).decode("utf-8", errors="replace"),
            stderr=b"".join(stderr_chunks).decode("utf-8", errors="replace"),
            error=None,
        )

    async def close(self) -> None:
        self._registry.pop(self.sandbox_id, None)
        await asyncio.to_thread(_cleanup_local_root, self._root_dir)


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
        timeout_seconds: int | None = None,
    ) -> RuntimeSandbox | None:
        del timeout_seconds
        return self._sandboxes.get(sandbox_id)


class E2BRuntimeSandbox:
    """Thin async wrapper over the synchronous E2B Sandbox SDK."""

    backend_name = "e2b"
    workspace_root = WORKSPACE_ROOT

    def __init__(self, sandbox) -> None:  # noqa: ANN001
        self._sandbox = sandbox
        self.sandbox_id = str(sandbox.sandbox_id)

    async def write_file(self, path: str, data: bytes) -> None:
        relative_path = _normalize_workspace_path(path)
        target_path = _workspace_target(relative_path)
        await asyncio.to_thread(self._sandbox.files.write, target_path, data)

    async def read_file(self, path: str) -> bytes:
        relative_path = _normalize_workspace_path(path)
        target_path = _workspace_target(relative_path)
        return await asyncio.to_thread(
            self._sandbox.files.read,
            target_path,
            "bytes",
        )

    async def list_directory(self, path: str = "") -> list[WorkspaceEntry]:
        relative_path = _normalize_workspace_path(path)
        target_path = _workspace_target(relative_path)
        entries = await asyncio.to_thread(self._sandbox.files.list, target_path, 1)
        return [
            WorkspaceEntry(
                path=_relative_from_workspace(str(entry.path)),
                name=str(entry.name),
                entry_type="directory"
                if getattr(entry.type, "value", entry.type) == "dir"
                else "file",
                size_bytes=None
                if getattr(entry.type, "value", entry.type) == "dir"
                else int(entry.size),
            )
            for entry in entries
        ]

    async def list_tree(self, path: str = "") -> list[WorkspaceEntry]:
        results: list[WorkspaceEntry] = []
        for entry in await self.list_directory(path):
            results.append(entry)
            if entry.entry_type == "directory":
                results.extend(await self.list_tree(entry.path))
        return results

    async def run_command(
        self,
        *,
        command: Sequence[str],
        envs: dict[str, str],
        timeout_seconds: float,
    ) -> SandboxCommandResult:
        from e2b.sandbox.commands.command_handle import CommandExitException

        result = await asyncio.to_thread(
            self._run_command_sync,
            shlex.join(command),
            envs,
            timeout_seconds,
        )
        if isinstance(result, CommandExitException):
            return SandboxCommandResult(
                exit_code=int(result.exit_code),
                stdout=str(result.stdout),
                stderr=str(result.stderr),
                error=None if result.error is None else str(result.error),
            )
        return SandboxCommandResult(
            exit_code=int(result.exit_code),
            stdout=str(result.stdout),
            stderr=str(result.stderr),
            error=None if result.error is None else str(result.error),
        )

    async def close(self) -> None:
        with suppress(Exception):
            await asyncio.to_thread(self._sandbox.kill)

    def _run_command_sync(
        self,
        command: str,
        envs: dict[str, str],
        timeout_seconds: float,
    ):  # noqa: ANN202
        from e2b.sandbox.commands.command_handle import CommandExitException

        try:
            return self._sandbox.commands.run(
                command,
                envs=envs,
                cwd=self.workspace_root,
                timeout=timeout_seconds,
            )
        except CommandExitException as exc:
            return exc


class E2BRuntimeSandboxProvider:
    """Create and reconnect E2B-backed sandboxes."""

    def __init__(
        self,
        *,
        template: str | None = None,
        timeout_seconds: int = 1800,
        allow_internet_access: bool = True,
        secure: bool = True,
    ) -> None:
        self._template = template
        self._timeout_seconds = timeout_seconds
        self._allow_internet_access = allow_internet_access
        self._secure = secure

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
        from e2b import Sandbox

        sandbox = await asyncio.to_thread(
            Sandbox.create,
            self._template,
            timeout_seconds,
            {
                **metadata,
                "session_id": session_id,
                "message_id": message_id,
                "attempt": str(attempt),
            },
            envs,
            self._secure,
            self._allow_internet_access,
        )
        await asyncio.to_thread(sandbox.files.make_dir, WORKSPACE_ROOT)
        return E2BRuntimeSandbox(sandbox)

    async def connect_sandbox(
        self,
        *,
        sandbox_id: str,
        timeout_seconds: int | None = None,
    ) -> RuntimeSandbox | None:
        from e2b import Sandbox
        from e2b.exceptions import SandboxException

        try:
            sandbox = await asyncio.to_thread(
                Sandbox.connect,
                sandbox_id,
                self._timeout_seconds if timeout_seconds is None else timeout_seconds,
            )
        except SandboxException:
            return None
        await asyncio.to_thread(sandbox.files.make_dir, WORKSPACE_ROOT)
        return E2BRuntimeSandbox(sandbox)


def _normalize_workspace_path(path: str) -> str:
    raw = path.strip()
    if raw in {"", "."}:
        return ""
    normalized = PurePosixPath(raw.replace("\\", "/"))
    if normalized.is_absolute():
        normalized = PurePosixPath(*normalized.parts[1:])
    cleaned_parts = [part for part in normalized.parts if part not in {"", "."}]
    if any(part == ".." for part in cleaned_parts):
        raise ValueError("workspace paths must stay within the sandbox workspace root.")
    return "/".join(cleaned_parts)


def _workspace_target(relative_path: str) -> str:
    if not relative_path:
        return WORKSPACE_ROOT
    return f"{WORKSPACE_ROOT}/{relative_path}"


def _relative_from_workspace(path: str) -> str:
    normalized = path.replace("\\", "/")
    if normalized.startswith(f"{WORKSPACE_ROOT}/"):
        normalized = normalized.removeprefix(f"{WORKSPACE_ROOT}/")
    elif normalized == WORKSPACE_ROOT:
        normalized = ""
    return _normalize_workspace_path(normalized)


def _to_workspace_relative(path: Path) -> str:
    relative = PurePosixPath(path.as_posix())
    return _normalize_workspace_path(relative.as_posix())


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


def _ensure_local_path_within_workspace(path: Path, workspace_root: Path) -> None:
    try:
        resolved = path.resolve(strict=False)
    except RuntimeError as exc:
        raise ValueError("workspace path resolution failed") from exc
    try:
        resolved.relative_to(workspace_root)
    except ValueError as exc:
        raise ValueError(
            "local sandbox paths must stay within the workspace root"
        ) from exc
