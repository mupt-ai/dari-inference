"""External sandbox-backed execution for managed PI tool calls."""

from __future__ import annotations

import shlex
from pathlib import PurePosixPath

from agent_host.contracts import (
    PiCompletedToolCall,
    PiToolExecutionContext,
    PiToolExecutionRequest,
    PreparedSessionExecution,
)

from ..runtime.environment import SessionRuntimeEnvironmentResolver
from ..sandboxes.sessions import SessionSandboxAcquireResult, SessionSandboxManager


class PiToolSandboxExecutor:
    """Execute built-in PI tools against the session-owned sandbox workspace."""

    def __init__(
        self,
        *,
        session_sandbox_manager: SessionSandboxManager,
        runtime_environment_resolver: SessionRuntimeEnvironmentResolver,
        command_timeout_seconds: int = 1800,
    ) -> None:
        self._session_sandbox_manager = session_sandbox_manager
        self._runtime_environment_resolver = runtime_environment_resolver
        self._command_timeout_seconds = command_timeout_seconds

    async def execute_tool_call(
        self,
        *,
        request: PiToolExecutionRequest,
        tool_context: PiToolExecutionContext | None = None,
        prepared: PreparedSessionExecution | None = None,
    ) -> PiCompletedToolCall:
        """Execute one prepared tool call and normalize the result."""
        resolved_tool_context, prepared_execution = _resolve_tool_context(
            tool_context=tool_context,
            prepared=prepared,
        )
        runtime_environment = (
            await self._runtime_environment_resolver.build_for_session(
                resolved_tool_context.session_id
            )
        )
        acquisition = await self._acquire_session_sandbox(
            tool_context=resolved_tool_context,
            prepared=prepared_execution,
            runtime_environment=runtime_environment,
        )
        sandbox = acquisition.sandbox

        try:
            result = await self._run_tool(
                sandbox=sandbox,
                request=request,
                runtime_environment=runtime_environment,
            )
            return PiCompletedToolCall(
                tool_call_id=request.tool_call_id,
                result=result,
                is_error=False,
            )
        except Exception as exc:
            return PiCompletedToolCall(
                tool_call_id=request.tool_call_id,
                result=_build_tool_error_result(str(exc)),
                is_error=True,
            )

    async def acquire_session_sandbox(
        self,
        *,
        tool_context: PiToolExecutionContext | None = None,
        prepared: PreparedSessionExecution | None = None,
    ) -> SessionSandboxAcquireResult:
        """Provision or reconnect the sandbox required for one tool-execution context."""
        resolved_tool_context, prepared_execution = _resolve_tool_context(
            tool_context=tool_context,
            prepared=prepared,
        )
        runtime_environment = (
            await self._runtime_environment_resolver.build_for_session(
                resolved_tool_context.session_id
            )
        )
        return await self._acquire_session_sandbox(
            tool_context=resolved_tool_context,
            prepared=prepared_execution,
            runtime_environment=runtime_environment,
        )

    async def _acquire_session_sandbox(
        self,
        *,
        tool_context: PiToolExecutionContext,
        prepared: PreparedSessionExecution | None,
        runtime_environment: dict[str, str],
    ):
        if prepared is not None and hasattr(
            self._session_sandbox_manager, "acquire_for_prepared_execution"
        ):
            return await self._session_sandbox_manager.acquire_for_prepared_execution(
                prepared,
                runtime_environment=runtime_environment,
            )
        if hasattr(self._session_sandbox_manager, "acquire_for_tool_execution"):
            return await self._session_sandbox_manager.acquire_for_tool_execution(
                tool_context,
                runtime_environment=runtime_environment,
            )
        raise RuntimeError("Session sandbox manager does not support tool execution.")

    async def _run_tool(
        self,
        *,
        sandbox,
        request: PiToolExecutionRequest,
        runtime_environment: dict[str, str],
    ):
        args = request.args
        if not isinstance(args, dict):
            raise RuntimeError("Managed PI tool arguments must be an object.")

        match request.tool_name:
            case "read":
                return await self._run_read_tool(sandbox=sandbox, args=args)
            case "write":
                return await self._run_write_tool(sandbox=sandbox, args=args)
            case "edit":
                return await self._run_edit_tool(sandbox=sandbox, args=args)
            case "bash":
                return await self._run_bash_tool(
                    sandbox=sandbox,
                    args=args,
                    runtime_environment=runtime_environment,
                )
            case "grep":
                return await self._run_grep_tool(
                    sandbox=sandbox,
                    args=args,
                    runtime_environment=runtime_environment,
                )
            case "find":
                return await self._run_find_tool(
                    sandbox=sandbox,
                    args=args,
                    runtime_environment=runtime_environment,
                )
            case "ls":
                return await self._run_ls_tool(
                    sandbox=sandbox,
                    args=args,
                    runtime_environment=runtime_environment,
                )
            case _:
                raise RuntimeError(
                    f"Unsupported managed PI tool {request.tool_name!r}."
                )

    async def _run_read_tool(self, *, sandbox, args: dict[str, object]) -> dict:
        file_path = _require_string(args, "filePath")
        resolved_path = _resolve_workspace_path(sandbox.workspace_root, file_path)
        data = await sandbox.read_file(resolved_path)
        text = data.decode("utf-8")
        return {
            "content": [{"type": "text", "text": text}],
            "details": {
                "filePath": file_path,
                "sizeBytes": len(data),
            },
        }

    async def _run_write_tool(self, *, sandbox, args: dict[str, object]) -> dict:
        file_path = _require_string(args, "filePath")
        content = _require_string(args, "content")
        resolved_path = _resolve_workspace_path(sandbox.workspace_root, file_path)
        await sandbox.write_file(resolved_path, content)
        return {
            "content": [{"type": "text", "text": f"Wrote {file_path}"}],
            "details": {
                "filePath": file_path,
                "bytesWritten": len(content.encode("utf-8")),
            },
        }

    async def _run_edit_tool(self, *, sandbox, args: dict[str, object]) -> dict:
        file_path = _require_string(args, "filePath")
        old_text = _require_string(args, "oldText")
        new_text = _require_string(args, "newText")
        replace_all = bool(args.get("replaceAll", False))
        resolved_path = _resolve_workspace_path(sandbox.workspace_root, file_path)
        original = (await sandbox.read_file(resolved_path)).decode("utf-8")
        if old_text not in original:
            raise RuntimeError(f"Did not find expected text in {file_path}.")
        updated = (
            original.replace(old_text, new_text)
            if replace_all
            else original.replace(old_text, new_text, 1)
        )
        await sandbox.write_file(resolved_path, updated)
        return {
            "content": [{"type": "text", "text": f"Edited {file_path}"}],
            "details": {"filePath": file_path, "replaceAll": replace_all},
        }

    async def _run_bash_tool(
        self,
        *,
        sandbox,
        args: dict[str, object],
        runtime_environment: dict[str, str],
    ) -> dict:
        command = _require_string(args, "command")
        timeout_seconds = _coerce_timeout(
            args.get("timeoutSeconds"),
            default=self._command_timeout_seconds,
        )
        result = await sandbox.run_command(
            command=("bash", "-lc", command),
            envs=runtime_environment,
            timeout_seconds=timeout_seconds,
        )
        if result.exit_code != 0:
            raise RuntimeError(
                result.stderr.strip() or result.error or "Command failed."
            )
        stdout = result.stdout.strip()
        stderr = result.stderr.strip()
        text = stdout or stderr or "(no output)"
        return {
            "content": [{"type": "text", "text": text}],
            "details": {
                "command": command,
                "exitCode": result.exit_code,
                "stdout": result.stdout,
                "stderr": result.stderr,
            },
        }

    async def _run_grep_tool(
        self,
        *,
        sandbox,
        args: dict[str, object],
        runtime_environment: dict[str, str],
    ) -> dict:
        pattern = _require_string(args, "pattern")
        path = _optional_string(args, "path") or "."
        resolved_path = _resolve_workspace_path(sandbox.workspace_root, path)
        escaped_pattern = shlex.quote(pattern)
        escaped_path = shlex.quote(resolved_path)
        command = (
            "command -v rg >/dev/null 2>&1 "
            f"&& rg -n -- {escaped_pattern} {escaped_path} "
            f"|| grep -R -n -- {escaped_pattern} {escaped_path}"
        )
        result = await sandbox.run_command(
            command=("bash", "-lc", command),
            envs=runtime_environment,
            timeout_seconds=self._command_timeout_seconds,
        )
        if result.exit_code not in {0, 1}:
            raise RuntimeError(
                result.stderr.strip() or result.error or "Search failed."
            )
        text = result.stdout.strip() or "(no matches)"
        return {
            "content": [{"type": "text", "text": text}],
            "details": {"pattern": pattern, "path": path},
        }

    async def _run_find_tool(
        self,
        *,
        sandbox,
        args: dict[str, object],
        runtime_environment: dict[str, str],
    ) -> dict:
        pattern = _require_string(args, "pattern")
        path = _optional_string(args, "path") or "."
        resolved_path = _resolve_workspace_path(sandbox.workspace_root, path)
        result = await sandbox.run_command(
            command=("find", resolved_path, "-name", pattern),
            envs=runtime_environment,
            timeout_seconds=self._command_timeout_seconds,
        )
        if result.exit_code != 0:
            raise RuntimeError(result.stderr.strip() or result.error or "Find failed.")
        text = result.stdout.strip() or "(no matches)"
        return {
            "content": [{"type": "text", "text": text}],
            "details": {"pattern": pattern, "path": path},
        }

    async def _run_ls_tool(
        self,
        *,
        sandbox,
        args: dict[str, object],
        runtime_environment: dict[str, str],
    ) -> dict:
        path = _optional_string(args, "path") or "."
        resolved_path = _resolve_workspace_path(sandbox.workspace_root, path)
        result = await sandbox.run_command(
            command=("ls", "-la", resolved_path),
            envs=runtime_environment,
            timeout_seconds=self._command_timeout_seconds,
        )
        if result.exit_code != 0:
            raise RuntimeError(result.stderr.strip() or result.error or "ls failed.")
        return {
            "content": [{"type": "text", "text": result.stdout.strip() or "(empty)"}],
            "details": {"path": path},
        }


def _resolve_workspace_path(workspace_root: str, candidate: str) -> str:
    relative = PurePosixPath(candidate)
    if relative.is_absolute():
        raise RuntimeError("Managed PI tool paths must be relative to the workspace.")
    if any(part in {"..", ""} for part in relative.parts):
        raise RuntimeError("Managed PI tool paths must stay within the workspace.")
    return str(PurePosixPath(workspace_root).joinpath(relative))


def _resolve_tool_context(
    *,
    tool_context: PiToolExecutionContext | None,
    prepared: PreparedSessionExecution | None,
) -> tuple[PiToolExecutionContext, PreparedSessionExecution | None]:
    if tool_context is not None and prepared is not None:
        raise RuntimeError(
            "Pass either tool_context or prepared to execute_tool_call, not both."
        )
    if tool_context is not None:
        return tool_context, prepared
    if prepared is not None:
        return prepared.as_tool_execution_context(), prepared
    raise RuntimeError("execute_tool_call requires tool_context or prepared.")


def _require_string(payload: dict[str, object], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value:
        raise RuntimeError(
            f"Managed PI tool argument {key!r} must be a non-empty string."
        )
    return value


def _optional_string(payload: dict[str, object], key: str) -> str | None:
    value = payload.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise RuntimeError(
            f"Managed PI tool argument {key!r} must be a string when provided."
        )
    return value


def _coerce_timeout(value: object, *, default: int) -> int:
    if value is None:
        return default
    if isinstance(value, (int, float)) and value > 0:
        return int(value)
    raise RuntimeError("Managed PI tool timeoutSeconds must be a positive number.")


def _build_tool_error_result(message: str) -> dict[str, object]:
    return {
        "content": [{"type": "text", "text": message}],
        "details": {"error": message},
    }
