"""E2B-backed sandbox implementations."""

from __future__ import annotations

import asyncio
import shlex
from contextlib import suppress
from collections.abc import Sequence

from .runtime import (
    BUNDLE_ROOT,
    WORKSPACE_ROOT,
    RuntimeSandbox,
    SandboxCommandResult,
)


def build_default_e2b_lifecycle() -> dict[str, str | bool]:
    """Return the default E2B lifecycle config for explicit pause/reconnect."""
    return {
        "on_timeout": "pause",
        "auto_resume": False,
    }


class E2BRuntimeSandbox:
    """Thin async wrapper over the synchronous E2B Sandbox SDK."""

    backend_name = "e2b"
    bundle_root = BUNDLE_ROOT
    workspace_root = WORKSPACE_ROOT

    def __init__(self, sandbox) -> None:  # noqa: ANN001
        self._sandbox = sandbox
        self.sandbox_id = str(sandbox.sandbox_id)

    async def run_command(
        self,
        *,
        command: Sequence[str],
        envs: dict[str, str],
        timeout_seconds: float,
        stdin_text: str | None = None,
    ) -> SandboxCommandResult:
        from e2b.sandbox.commands.command_handle import CommandExitException

        result = await asyncio.to_thread(
            self._run_command_sync,
            shlex.join(command),
            envs,
            timeout_seconds,
            stdin_text,
        )
        if isinstance(result, CommandExitException):
            return SandboxCommandResult(
                exit_code=int(result.exit_code),
                stdout=str(result.stdout),
                stderr=str(result.stderr),
                error=_normalize_command_error(result.error),
            )
        return SandboxCommandResult(
            exit_code=int(result.exit_code),
            stdout=str(result.stdout),
            stderr=str(result.stderr),
            error=_normalize_command_error(result.error),
        )

    async def path_exists(self, path: str) -> bool:
        return await asyncio.to_thread(self._sandbox.files.exists, path)

    async def make_dir(self, path: str) -> bool:
        return await asyncio.to_thread(self._sandbox.files.make_dir, path)

    async def read_file(self, path: str) -> bytes:
        data = await asyncio.to_thread(self._sandbox.files.read, path, "bytes")
        return bytes(data)

    async def write_file(self, path: str, data: bytes | str) -> None:
        await asyncio.to_thread(self._sandbox.files.write, path, data)

    async def close(self) -> None:
        with suppress(Exception):
            await asyncio.to_thread(self._sandbox.kill)

    async def pause(self) -> None:
        await asyncio.to_thread(self._sandbox.pause)

    def _run_command_sync(
        self,
        command: str,
        envs: dict[str, str],
        timeout_seconds: float,
        stdin_text: str | None,
    ):  # noqa: ANN202
        from e2b.sandbox.commands.command_handle import CommandExitException

        try:
            if stdin_text is None:
                return self._sandbox.commands.run(
                    command,
                    envs=envs,
                    cwd=self.workspace_root,
                    timeout=timeout_seconds,
                )

            handle = self._sandbox.commands.run(
                command,
                background=True,
                envs=envs,
                cwd=self.workspace_root,
                stdin=True,
                timeout=timeout_seconds,
            )
            self._sandbox.commands.send_stdin(handle.pid, stdin_text)
            return handle.wait()
        except CommandExitException as exc:
            return exc


class E2BRuntimeSandboxProvider:
    """Create E2B-backed sandboxes."""

    def __init__(
        self,
        *,
        template: str | None = None,
        api_key: str | None = None,
        secure: bool = True,
    ) -> None:
        self._template = template
        self._api_key = api_key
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
            template=self._template,
            timeout=timeout_seconds,
            lifecycle=build_default_e2b_lifecycle(),
            metadata={
                **metadata,
                "session_id": session_id,
                "message_id": message_id,
                "attempt": str(attempt),
            },
            envs=envs,
            api_key=self._api_key,
            secure=self._secure,
        )
        await asyncio.to_thread(sandbox.files.make_dir, BUNDLE_ROOT)
        await asyncio.to_thread(sandbox.files.make_dir, WORKSPACE_ROOT)
        return E2BRuntimeSandbox(sandbox)

    async def connect_sandbox(
        self,
        *,
        sandbox_id: str,
        timeout_seconds: int,
    ) -> RuntimeSandbox:
        from e2b import Sandbox

        sandbox = await asyncio.to_thread(
            Sandbox.connect,
            sandbox_id,
            api_key=self._api_key,
            timeout=timeout_seconds,
        )
        return E2BRuntimeSandbox(sandbox)


def _normalize_command_error(value: object) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text or None
