"""External sandbox-backed execution for managed PI tool calls."""

from __future__ import annotations

import asyncio
import base64
import fnmatch
import json
import shlex
import shutil
import subprocess
from pathlib import Path, PurePosixPath

from agent_host.contracts import (
    AgentManifest,
    CustomTool,
    PiCompletedToolCall,
    PiToolExecutionContext,
    PiToolExecutionRequest,
    PreparedSessionExecution,
)

from ..custom_tool_paths import build_custom_tool_bundle_root
from .custom_tool_runners import (
    PYTHON_CUSTOM_TOOL_RUNNER,
    TYPESCRIPT_CUSTOM_TOOL_RUNNER,
)
from ..projected_skills import materialize_projected_skills_archive
from ..runtime.environment import SessionRuntimeEnvironmentResolver
from ..sandboxes.sessions import SessionSandboxAcquireResult, SessionSandboxManager

_CUSTOM_TOOL_RUNNERS_ROOT = (
    PurePosixPath(".dari") / "agent-resources" / "custom-tool-runners"
)
_CUSTOM_TOOL_RESULTS_ROOT = (
    PurePosixPath(".dari") / "agent-resources" / "custom-tool-results"
)
_PYTHON_CUSTOM_TOOL_RUNNER_PATH = _CUSTOM_TOOL_RUNNERS_ROOT / "python_runner.py"
_TYPESCRIPT_CUSTOM_TOOL_RUNNER_PATH = (
    _CUSTOM_TOOL_RUNNERS_ROOT / "typescript_runner.mjs"
)
_CONFIG_ERROR_PREFIX = "DARI_CUSTOM_TOOL_CONFIG_ERROR:"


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
        try:
            resolved_tool_context, prepared_execution = _resolve_tool_context(
                tool_context=tool_context,
                prepared=prepared,
            )
            projected_result = await self._maybe_run_projected_skill_tool(
                request=request,
                tool_context=resolved_tool_context,
            )
            if projected_result is not None:
                return PiCompletedToolCall(
                    tool_call_id=request.tool_call_id,
                    result=projected_result,
                    is_error=False,
                )
            _reject_projected_skill_shell_access(
                request=request,
                projected_root=resolved_tool_context.projected_skills_root,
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
            result = await self._run_tool(
                sandbox=sandbox,
                request=request,
                runtime_environment=runtime_environment,
                prepared=prepared_execution,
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

    async def _maybe_run_projected_skill_tool(
        self,
        *,
        request: PiToolExecutionRequest,
        tool_context: PiToolExecutionContext,
    ) -> dict | None:
        if not isinstance(request.args, dict):
            return None
        projected_root = tool_context.projected_skills_root
        projected_archive = tool_context.projected_skills_archive_base64
        if not projected_root or not projected_archive:
            return None

        projected_path = _maybe_projected_path(
            request=request,
            projected_root=projected_root,
        )
        if projected_path is None:
            return None

        materialize_projected_skills_archive(
            archive_bytes=base64.b64decode(projected_archive, validate=True),
            target_root=Path(projected_root),
        )
        resolved_path = _require_projected_path(projected_root, str(projected_path))
        match request.tool_name:
            case "read":
                return await self._run_projected_read_tool(
                    file_path=_require_path_arg(request.args),
                    resolved_path=resolved_path,
                )
            case "grep":
                return await self._run_projected_grep_tool(
                    args=request.args,
                    resolved_path=resolved_path,
                )
            case "find":
                return await self._run_projected_find_tool(
                    args=request.args,
                    resolved_path=resolved_path,
                )
            case "ls":
                return await self._run_projected_ls_tool(
                    args=request.args,
                    resolved_path=resolved_path,
                )
            case _:
                return None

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
        prepared: PreparedSessionExecution | None,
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
                custom_tool = _resolve_main_custom_tool(
                    prepared=prepared,
                    tool_name=request.tool_name,
                )
                if custom_tool is None:
                    raise RuntimeError(
                        f"Unsupported managed PI tool {request.tool_name!r}."
                    )
                return await self._run_custom_tool(
                    sandbox=sandbox,
                    request=request,
                    runtime_environment=runtime_environment,
                    custom_tool=custom_tool,
                )

    async def _run_read_tool(self, *, sandbox, args: dict[str, object]) -> dict:
        file_path = _require_path_arg(args)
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
        file_path = _require_path_arg(args)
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
        file_path = _require_path_arg(args)
        edits = _coerce_edit_replacements(args)
        resolved_path = _resolve_workspace_path(sandbox.workspace_root, file_path)
        original = (await sandbox.read_file(resolved_path)).decode("utf-8")
        updated = _apply_exact_text_edits(original, edits, file_path=file_path)
        await sandbox.write_file(resolved_path, updated)
        return {
            "content": [{"type": "text", "text": f"Edited {file_path}"}],
            "details": {
                "filePath": file_path,
                "replaceAll": False,
                "editCount": len(edits),
            },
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

    async def _run_custom_tool(
        self,
        *,
        sandbox,
        request: PiToolExecutionRequest,
        runtime_environment: dict[str, str],
        custom_tool: CustomTool,
    ) -> dict:
        if custom_tool.execution_mode != "main":
            raise RuntimeError(
                "Managed Pi custom tools only support execution_mode 'main'."
            )

        runner_command, runner_environment = await self._prepare_custom_tool_runner(
            sandbox=sandbox,
            custom_tool=custom_tool,
            request=request,
        )
        max_attempts = 1 + (custom_tool.retries or 0)
        timeout_seconds = custom_tool.timeout_seconds or self._command_timeout_seconds

        last_error: RuntimeError | None = None
        for attempt_index in range(max_attempts):
            output_path = _build_custom_tool_output_path(
                sandbox_workspace_root=sandbox.workspace_root,
                tool_call_id=request.tool_call_id,
            )
            await _clear_custom_tool_output_path(sandbox, output_path)
            result = await sandbox.run_command(
                command=runner_command,
                envs={**runtime_environment, **runner_environment},
                timeout_seconds=timeout_seconds,
                stdin_text=json.dumps(request.args),
            )
            try:
                return await _normalize_custom_tool_result(
                    sandbox=sandbox,
                    result=result,
                    output_path=output_path,
                    custom_tool=custom_tool,
                )
            except RuntimeError as exc:
                last_error = exc
                if not _is_retryable_custom_tool_error(exc, result=result):
                    raise
                if attempt_index + 1 >= max_attempts:
                    raise
        assert last_error is not None
        raise last_error

    async def _prepare_custom_tool_runner(
        self,
        *,
        sandbox,
        custom_tool: CustomTool,
        request: PiToolExecutionRequest,
    ) -> tuple[tuple[str, ...], dict[str, str]]:
        handler_relative_path, handler_export = _parse_custom_tool_handler(
            custom_tool.handler
        )
        custom_tool_bundle_root = build_custom_tool_bundle_root(sandbox.workspace_root)
        handler_path = _resolve_bundle_path(
            bundle_root=custom_tool_bundle_root,
            candidate=handler_relative_path,
        )
        output_path = _build_custom_tool_output_path(
            sandbox_workspace_root=sandbox.workspace_root,
            tool_call_id=request.tool_call_id,
        )
        await _materialize_custom_tool_runners(sandbox)

        base_environment = {
            "DARI_TOOL_HANDLER_PATH": handler_path,
            "DARI_TOOL_HANDLER_EXPORT": handler_export,
            "DARI_TOOL_OUTPUT_PATH": output_path,
            "DARI_TOOL_BUNDLE_ROOT": custom_tool_bundle_root,
            "DARI_TOOL_WORKSPACE_ROOT": sandbox.workspace_root,
        }
        match custom_tool.runtime:
            case "python":
                return (
                    (
                        "python3",
                        _sandbox_path(
                            sandbox.workspace_root, _PYTHON_CUSTOM_TOOL_RUNNER_PATH
                        ),
                    ),
                    base_environment,
                )
            case "typescript":
                return (
                    (
                        "sh",
                        "-lc",
                        "if command -v tsx >/dev/null 2>&1; then "
                        + "exec tsx "
                        + shlex.quote(
                            _sandbox_path(
                                sandbox.workspace_root,
                                _TYPESCRIPT_CUSTOM_TOOL_RUNNER_PATH,
                            )
                        )
                        + "; else exec node --experimental-strip-types "
                        + shlex.quote(
                            _sandbox_path(
                                sandbox.workspace_root,
                                _TYPESCRIPT_CUSTOM_TOOL_RUNNER_PATH,
                            )
                        )
                        + "; fi",
                    ),
                    base_environment,
                )
            case _:
                raise RuntimeError(
                    f"Managed custom tool runtime {custom_tool.runtime!r} is not supported."
                )

    async def _run_projected_read_tool(
        self,
        *,
        file_path: str,
        resolved_path: Path,
    ) -> dict:
        if not resolved_path.is_file():
            raise RuntimeError(f"Projected skill file {file_path} was not found.")
        data = await asyncio.to_thread(resolved_path.read_bytes)
        return {
            "content": [{"type": "text", "text": data.decode("utf-8")}],
            "details": {
                "filePath": file_path,
                "sizeBytes": len(data),
            },
        }

    async def _run_projected_grep_tool(
        self,
        *,
        args: dict[str, object],
        resolved_path: Path,
    ) -> dict:
        pattern = _require_string(args, "pattern")
        path = _optional_string(args, "path") or "."
        text = await _run_local_grep(
            pattern=pattern,
            resolved_path=resolved_path,
            timeout_seconds=self._command_timeout_seconds,
        )
        return {
            "content": [{"type": "text", "text": text}],
            "details": {"pattern": pattern, "path": path},
        }

    async def _run_projected_find_tool(
        self,
        *,
        args: dict[str, object],
        resolved_path: Path,
    ) -> dict:
        pattern = _require_string(args, "pattern")
        path = _optional_string(args, "path") or "."
        matches = await asyncio.to_thread(
            _find_local_matches,
            resolved_path,
            pattern,
        )
        return {
            "content": [{"type": "text", "text": matches}],
            "details": {"pattern": pattern, "path": path},
        }

    async def _run_projected_ls_tool(
        self,
        *,
        args: dict[str, object],
        resolved_path: Path,
    ) -> dict:
        path = _optional_string(args, "path") or "."
        text = await _run_local_ls(
            resolved_path=resolved_path,
            timeout_seconds=self._command_timeout_seconds,
        )
        return {
            "content": [{"type": "text", "text": text}],
            "details": {"path": path},
        }


async def _materialize_custom_tool_runners(sandbox) -> None:
    await sandbox.write_file(
        _sandbox_path(sandbox.workspace_root, _PYTHON_CUSTOM_TOOL_RUNNER_PATH),
        PYTHON_CUSTOM_TOOL_RUNNER,
    )
    await sandbox.write_file(
        _sandbox_path(sandbox.workspace_root, _TYPESCRIPT_CUSTOM_TOOL_RUNNER_PATH),
        TYPESCRIPT_CUSTOM_TOOL_RUNNER,
    )


def _build_custom_tool_output_path(
    *,
    sandbox_workspace_root: str,
    tool_call_id: str,
) -> str:
    relative_path = _CUSTOM_TOOL_RESULTS_ROOT / f"{tool_call_id}.json"
    return _sandbox_path(sandbox_workspace_root, relative_path)


async def _clear_custom_tool_output_path(sandbox, output_path: str) -> None:
    await sandbox.run_command(
        command=("sh", "-c", "rm -f " + shlex.quote(output_path)),
        envs={},
        timeout_seconds=30,
    )


async def _normalize_custom_tool_result(
    *,
    sandbox,
    result,
    output_path: str,
    custom_tool: CustomTool,
) -> dict[str, object]:
    if result.exit_code != 0:
        raise _custom_tool_process_error(
            custom_tool=custom_tool,
            result=result,
        )
    try:
        output_payload = json.loads(
            (await sandbox.read_file(output_path)).decode("utf-8")
        )
    except FileNotFoundError as exc:
        raise RuntimeError(
            f"Managed custom tool {custom_tool.name!r} completed without writing an output envelope."
        ) from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"Managed custom tool {custom_tool.name!r} wrote an invalid JSON output envelope."
        ) from exc

    if not isinstance(output_payload, dict) or "result" not in output_payload:
        raise RuntimeError(
            f"Managed custom tool {custom_tool.name!r} wrote an invalid output envelope."
        )

    raw_output = output_payload.get("result")
    return {
        "content": [
            {
                "type": "text",
                "text": _render_custom_tool_output_text(raw_output),
            }
        ],
        "details": {"output": raw_output},
    }


def _custom_tool_process_error(*, custom_tool: CustomTool, result) -> RuntimeError:
    stderr = result.stderr.strip()
    error_text = result.error or ""
    if _CONFIG_ERROR_PREFIX in stderr:
        message = stderr[stderr.index(_CONFIG_ERROR_PREFIX) :].splitlines()[0]
        return RuntimeError(message)
    if result.exit_code == 127 or "No such file or directory" in error_text:
        interpreter = "python3" if custom_tool.runtime == "python" else "node"
        return RuntimeError(
            f"Managed custom tool {custom_tool.name!r} requires {interpreter} inside the sandbox."
        )
    if custom_tool.runtime == "typescript" and (
        "--experimental-strip-types" in stderr
        or "bad option" in stderr
        or "unknown option" in stderr
    ):
        return RuntimeError(
            "Managed custom TypeScript tools require 'tsx' or a Node runtime that supports '--experimental-strip-types'."
        )
    message = stderr or error_text or "Managed custom tool execution failed."
    return RuntimeError(message)


def _is_retryable_custom_tool_error(exc: RuntimeError, *, result) -> bool:
    message = str(exc)
    if _CONFIG_ERROR_PREFIX in message:
        return False
    if "requires python3 inside the sandbox" in message:
        return False
    if "requires a Node runtime that supports" in message:
        return False
    return result.exit_code != 0 or "output envelope" in message


def _render_custom_tool_output_text(value: object) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _parse_custom_tool_handler(handler: str) -> tuple[str, str]:
    module_path, separator, export_name = handler.partition(":")
    if not separator or not export_name:
        raise RuntimeError(
            f"Managed custom tool handler {handler!r} must be formatted as '<path>:<export>'."
        )
    return module_path, export_name


def _resolve_main_custom_tool(
    *,
    prepared: PreparedSessionExecution | None,
    tool_name: str,
) -> CustomTool | None:
    if prepared is None or not prepared.manifest_json:
        return None
    manifest = AgentManifest.from_stored_object(prepared.manifest_json)
    for tool in manifest.custom_tools:
        if tool.name == tool_name:
            return tool
    return None


def _resolve_bundle_path(*, bundle_root: str, candidate: str) -> str:
    relative = PurePosixPath(candidate)
    if relative.is_absolute():
        raise RuntimeError("Managed custom tool bundle paths must be relative.")
    if any(part in {"", ".", ".."} for part in relative.parts):
        raise RuntimeError(
            "Managed custom tool bundle paths must stay within the configured managed bundle root."
        )
    return str(PurePosixPath(bundle_root).joinpath(relative))


def _sandbox_path(root: str, relative_path: PurePosixPath) -> str:
    return str(PurePosixPath(root).joinpath(relative_path))


def _resolve_workspace_path(workspace_root: str, candidate: str) -> str:
    relative = PurePosixPath(candidate)
    if relative.is_absolute():
        raise RuntimeError("Managed PI tool paths must be relative to the workspace.")
    if any(part in {"..", ""} for part in relative.parts):
        raise RuntimeError("Managed PI tool paths must stay within the workspace.")
    return str(PurePosixPath(workspace_root).joinpath(relative))


def _maybe_projected_path(
    *,
    request: PiToolExecutionRequest,
    projected_root: str,
) -> Path | None:
    args = request.args
    assert isinstance(args, dict)
    match request.tool_name:
        case "read":
            return _optional_projected_path(
                projected_root=projected_root,
                candidate=_require_path_arg(args),
            )
        case "grep" | "find" | "ls":
            candidate = _optional_string(args, "path")
            if candidate is None:
                return None
            return _optional_projected_path(
                projected_root=projected_root,
                candidate=candidate,
            )
        case _:
            return None


def _optional_projected_path(*, projected_root: str, candidate: str) -> Path | None:
    if not PurePosixPath(candidate).is_absolute():
        return None
    return _require_projected_path(projected_root, candidate)


def _reject_projected_skill_shell_access(
    *,
    request: PiToolExecutionRequest,
    projected_root: str | None,
) -> None:
    if request.tool_name != "bash" or not projected_root:
        return
    args = request.args
    if not isinstance(args, dict):
        return
    command = _optional_string(args, "command")
    if not command:
        return
    candidate_roots = {
        projected_root.rstrip("/"),
        str(Path(projected_root).resolve()).rstrip("/"),
    }
    if any(root and root in command for root in candidate_roots):
        raise RuntimeError(
            "Managed PI bash commands must not reference the projected skill root."
        )


def _require_projected_path(projected_root: str, candidate: str) -> Path:
    root = Path(projected_root).resolve()
    resolved_candidate = Path(candidate).resolve()
    try:
        resolved_candidate.relative_to(root)
    except ValueError as exc:
        raise RuntimeError(
            "Managed PI tool absolute paths must stay within the projected skill root."
        ) from exc
    return resolved_candidate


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


def _require_path_arg(payload: dict[str, object]) -> str:
    for key in ("path", "filePath"):
        value = payload.get(key)
        if value is None:
            continue
        if not isinstance(value, str) or not value:
            raise RuntimeError(
                f"Managed PI tool argument {key!r} must be a non-empty string."
            )
        return value
    raise RuntimeError("Managed PI tool argument 'path' must be a non-empty string.")


def _optional_string(payload: dict[str, object], key: str) -> str | None:
    value = payload.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise RuntimeError(
            f"Managed PI tool argument {key!r} must be a string when provided."
        )
    return value


def _coerce_edit_replacements(
    payload: dict[str, object],
) -> list[tuple[str, str]]:
    raw_edits = payload.get("edits")
    if raw_edits is None:
        return [
            (
                _require_string(payload, "oldText"),
                _require_string(payload, "newText"),
            )
        ]
    if not isinstance(raw_edits, list) or not raw_edits:
        raise RuntimeError(
            "Managed PI tool argument 'edits' must contain at least one replacement."
        )
    edits: list[tuple[str, str]] = []
    for index, raw_edit in enumerate(raw_edits):
        if not isinstance(raw_edit, dict):
            raise RuntimeError(f"Managed PI tool edit {index} must be an object.")
        edits.append(
            (
                _require_string(raw_edit, "oldText"),
                _require_string(raw_edit, "newText"),
            )
        )
    return edits


def _apply_exact_text_edits(
    original: str,
    edits: list[tuple[str, str]],
    *,
    file_path: str,
) -> str:
    replacements: list[tuple[int, int, str]] = []
    for old_text, new_text in edits:
        start = original.find(old_text)
        if start < 0:
            raise RuntimeError(f"Did not find expected text in {file_path}.")
        if original.find(old_text, start + 1) >= 0:
            raise RuntimeError(
                f"Edit text in {file_path} must match exactly one location."
            )
        end = start + len(old_text)
        replacements.append((start, end, new_text))
    replacements.sort(key=lambda item: item[0])
    for (_, previous_end, _), (start, _, _) in zip(replacements, replacements[1:]):
        if start < previous_end:
            raise RuntimeError(
                f"Managed PI edit replacements must not overlap in {file_path}."
            )

    updated_parts: list[str] = []
    cursor = 0
    for start, end, new_text in replacements:
        updated_parts.append(original[cursor:start])
        updated_parts.append(new_text)
        cursor = end
    updated_parts.append(original[cursor:])
    return "".join(updated_parts)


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


def _find_local_matches(resolved_path: Path, pattern: str) -> str:
    matches: list[str] = []
    if resolved_path.is_file():
        if fnmatch.fnmatch(resolved_path.name, pattern):
            matches.append(str(resolved_path))
    else:
        for candidate in sorted(resolved_path.rglob("*")):
            if candidate.is_file() and fnmatch.fnmatch(candidate.name, pattern):
                matches.append(str(candidate))
    return "\n".join(matches) if matches else "(no matches)"


async def _run_local_grep(
    *,
    pattern: str,
    resolved_path: Path,
    timeout_seconds: int,
) -> str:
    rg_path = shutil.which("rg")
    if rg_path is not None:
        command = [rg_path, "-n", "--", pattern, str(resolved_path)]
    else:
        grep_path = shutil.which("grep")
        if grep_path is None:
            raise RuntimeError("Neither rg nor grep is available for projected grep.")
        command = [grep_path, "-R", "-n", "--", pattern, str(resolved_path)]
    completed = await asyncio.to_thread(
        subprocess.run,
        command,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout_seconds,
    )
    if completed.returncode not in {0, 1}:
        raise RuntimeError(completed.stderr.strip() or "Search failed.")
    return completed.stdout.strip() or "(no matches)"


async def _run_local_ls(
    *,
    resolved_path: Path,
    timeout_seconds: int,
) -> str:
    ls_path = shutil.which("ls")
    if ls_path is None:
        raise RuntimeError("ls is not available for projected skill reads.")
    completed = await asyncio.to_thread(
        subprocess.run,
        [ls_path, "-la", str(resolved_path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout_seconds,
    )
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.strip() or "ls failed.")
    return completed.stdout.strip() or "(empty)"
