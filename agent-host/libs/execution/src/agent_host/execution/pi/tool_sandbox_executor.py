"""External sandbox-backed execution for managed PI tool calls."""

from __future__ import annotations

from contextlib import suppress
import json
import re
import shlex
import time
from pathlib import PurePosixPath

from agent_host.contracts import (
    PiCompletedToolCall,
    PiManagedCustomTool,
    PiToolExecutionContext,
    PiToolExecutionRequest,
    PreparedSessionExecution,
)
from agent_host.contracts.payload_helpers import optional_string, require_string
from agent_host.observability import capture as capture_event

from ..source_bundle_paths import (
    MANAGED_SOURCE_BUNDLE_ROOT,
    build_managed_source_bundle_root,
)
from .custom_tool_runners import (
    PYTHON_CUSTOM_TOOL_RUNNER,
    TYPESCRIPT_CUSTOM_TOOL_RUNNER,
)
from ..runtime.environment import SessionRuntimeEnvironmentResolver
from ..sandboxes.sessions import SessionSandboxAcquireResult, SessionSandboxManager

_BUILTIN_TOOL_NAMES = frozenset({"read", "write", "edit", "bash", "grep", "find", "ls"})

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
_TYPESCRIPT_STDERR_NOISE_PATTERNS = (
    re.compile(
        r"^(?:sh|bash):(?: line)? \d+: source: (?:not found|command not found)$"
    ),
    re.compile(r"^source: (?:not found|command not found)$"),
)
_DEFAULT_READ_LINE_LIMIT = 2000
_MAX_READ_TEXT_CHARS = 50 * 1024
_MAX_TOOL_STRING_CHARS = 64 * 1024
_MAX_TOOL_COLLECTION_ITEMS = 200
_TRUNCATION_NOTE = (
    "\n\n[Output truncated by Dari to keep the session payload below platform limits.]"
)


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
        raise_on_managed_custom_tool_error: bool = False,
    ) -> PiCompletedToolCall:
        """Execute one prepared tool call and normalize the result."""
        started_at = time.monotonic()
        session_id: str | None = None
        organization_id: str | None = None
        user_id: str | None = None
        try:
            resolved_tool_context, prepared_execution = _resolve_tool_context(
                tool_context=tool_context,
                prepared=prepared,
            )
            session_id = resolved_tool_context.session_id
            organization_id = resolved_tool_context.organization_id
            user_id = resolved_tool_context.created_by_user_id
            runtime_environment = (
                await self._runtime_environment_resolver.build_sandbox_environment(
                    resolved_tool_context.session_id
                )
            )
            acquisition = await self._acquire_session_sandbox(
                tool_context=resolved_tool_context,
                prepared=prepared_execution,
                runtime_environment=runtime_environment,
            )
            sandbox = acquisition.sandbox
            result = _truncate_tool_result_payload(
                await self._run_tool(
                    sandbox=sandbox,
                    request=request,
                    runtime_environment=runtime_environment,
                    prepared=prepared_execution,
                )
            )
            _emit_tool_call_event(
                request=request,
                session_id=session_id,
                organization_id=organization_id,
                user_id=user_id,
                started_at=started_at,
                status="success",
                error_type=None,
            )
            return PiCompletedToolCall(
                tool_call_id=request.tool_call_id,
                result=result,
                is_error=False,
            )
        except Exception as exc:
            _emit_tool_call_event(
                request=request,
                session_id=session_id,
                organization_id=organization_id,
                user_id=user_id,
                started_at=started_at,
                status="error",
                error_type=type(exc).__name__,
            )
            if raise_on_managed_custom_tool_error and isinstance(
                exc, ManagedCustomToolExecutionError
            ):
                raise
            return PiCompletedToolCall(
                tool_call_id=request.tool_call_id,
                result=_truncate_tool_result_payload(
                    _build_tool_error_result(str(exc))
                ),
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
            await self._runtime_environment_resolver.build_sandbox_environment(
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
        offset = _coerce_positive_int(args.get("offset"), default=1, name="offset")
        limit = _coerce_positive_int(
            args.get("limit"), default=_DEFAULT_READ_LINE_LIMIT, name="limit"
        )
        window, line_count, truncated_by_lines = _slice_text_lines(
            text,
            offset=offset,
            limit=limit,
        )
        window = _truncate_text(window, max_chars=_MAX_READ_TEXT_CHARS)
        details: dict[str, object] = {
            "filePath": file_path,
            "sizeBytes": len(data),
        }
        if truncated_by_lines:
            details.update(
                {
                    "offset": offset,
                    "limit": limit,
                    "lineCount": line_count,
                    "truncated": True,
                }
            )
        return {
            "content": [{"type": "text", "text": window}],
            "details": details,
        }

    async def _run_write_tool(self, *, sandbox, args: dict[str, object]) -> dict:
        file_path = _require_path_arg(args)
        content = require_string(args, "content", label="managed PI tool argument")
        _reject_source_bundle_mutation(file_path)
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
        _reject_source_bundle_mutation(file_path)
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
        command = require_string(args, "command", label="managed PI tool argument")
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
        pattern = require_string(args, "pattern", label="managed PI tool argument")
        path = optional_string(args, "path", label="managed PI tool argument") or "."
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
        pattern = require_string(args, "pattern", label="managed PI tool argument")
        path = optional_string(args, "path", label="managed PI tool argument") or "."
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
        path = optional_string(args, "path", label="managed PI tool argument") or "."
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
        custom_tool: PiManagedCustomTool,
    ) -> dict:
        runner_command, runner_environment = await self._prepare_custom_tool_runner(
            sandbox=sandbox,
            custom_tool=custom_tool,
            request=request,
        )
        timeout_seconds = custom_tool.timeout_seconds or self._command_timeout_seconds
        output_path = _build_custom_tool_output_path(
            sandbox_workspace_root=sandbox.workspace_root,
            tool_call_id=request.tool_call_id,
        )
        await _clear_custom_tool_output_path(sandbox, output_path)
        try:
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
                raise ManagedCustomToolExecutionError(
                    tool_call_id=request.tool_call_id,
                    tool_name=request.tool_name,
                    result=_truncate_tool_result_payload(
                        _build_tool_error_result(str(exc))
                    ),
                    retryable=_is_retryable_custom_tool_error(exc, result=result),
                ) from exc
        finally:
            await _delete_custom_tool_output_path_best_effort(sandbox, output_path)

    async def _prepare_custom_tool_runner(
        self,
        *,
        sandbox,
        custom_tool: PiManagedCustomTool,
        request: PiToolExecutionRequest,
    ) -> tuple[tuple[str, ...], dict[str, str]]:
        handler_relative_path, handler_export = _parse_custom_tool_handler(
            custom_tool.handler
        )
        source_bundle_root = build_managed_source_bundle_root(sandbox.workspace_root)
        handler_path = _resolve_bundle_path(
            bundle_root=source_bundle_root,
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
            "DARI_SOURCE_BUNDLE_ROOT": source_bundle_root,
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


class ManagedCustomToolExecutionError(RuntimeError):
    def __init__(
        self,
        *,
        tool_call_id: str,
        tool_name: str,
        result: dict[str, object],
        retryable: bool,
    ) -> None:
        self.tool_call_id = tool_call_id
        self.tool_name = tool_name
        self.result = result
        self.retryable = retryable
        super().__init__(result["details"]["error"])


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


async def _delete_custom_tool_output_path_best_effort(
    sandbox,
    output_path: str,
) -> None:
    with suppress(Exception):
        await _clear_custom_tool_output_path(sandbox, output_path)


async def _normalize_custom_tool_result(
    *,
    sandbox,
    result,
    output_path: str,
    custom_tool: PiManagedCustomTool,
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


def _custom_tool_process_error(
    *, custom_tool: PiManagedCustomTool, result
) -> RuntimeError:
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
    message = _clean_custom_tool_stderr(
        stderr,
        runtime=custom_tool.runtime,
    )
    if not message:
        message = error_text or stderr or "Managed custom tool execution failed."
    return RuntimeError(message)


def _clean_custom_tool_stderr(
    stderr: str,
    *,
    runtime: str,
) -> str:
    if runtime != "typescript":
        return stderr
    lines = [line for line in stderr.splitlines() if line.strip()]
    filtered = [
        line
        for line in lines
        if not any(
            pattern.fullmatch(line) for pattern in _TYPESCRIPT_STDERR_NOISE_PATTERNS
        )
    ]
    return "\n".join(filtered).strip()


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
) -> PiManagedCustomTool | None:
    if prepared is None:
        return None
    for tool in prepared.managed_custom_tools:
        if tool.name == tool_name:
            return tool
    return None


def _resolve_bundle_path(*, bundle_root: str, candidate: str) -> str:
    relative = PurePosixPath(candidate)
    if relative.is_absolute():
        raise RuntimeError("Managed source bundle paths must be relative.")
    if any(part in {"", ".", ".."} for part in relative.parts):
        raise RuntimeError(
            "Managed source bundle paths must stay within the configured managed source-bundle root."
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


def _reject_source_bundle_mutation(candidate: str) -> None:
    relative = PurePosixPath(candidate)
    if relative.is_absolute():
        return
    if (
        relative == MANAGED_SOURCE_BUNDLE_ROOT
        or MANAGED_SOURCE_BUNDLE_ROOT in relative.parents
    ):
        raise RuntimeError(
            "Managed PI write/edit tools must not modify .dari/agent-resources/source-bundle."
        )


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


def _coerce_edit_replacements(
    payload: dict[str, object],
) -> list[tuple[str, str]]:
    raw_edits = payload.get("edits")
    if raw_edits is None:
        return [
            (
                require_string(payload, "oldText", label="managed PI tool argument"),
                require_string(payload, "newText", label="managed PI tool argument"),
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
                require_string(raw_edit, "oldText", label="managed PI tool argument"),
                require_string(raw_edit, "newText", label="managed PI tool argument"),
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


def _coerce_positive_int(value: object, *, default: int, name: str) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        raise RuntimeError(f"Managed PI tool {name} must be a positive integer.")
    if isinstance(value, (int, float)) and value > 0:
        return int(value)
    raise RuntimeError(f"Managed PI tool {name} must be a positive integer.")


def _slice_text_lines(
    text: str,
    *,
    offset: int,
    limit: int,
) -> tuple[str, int, bool]:
    lines = text.splitlines(keepends=True)
    if not lines and text:
        lines = [text]
    start = max(0, offset - 1)
    end = start + limit
    selected = "".join(lines[start:end])
    truncated = start > 0 or end < len(lines)
    if truncated:
        selected += _TRUNCATION_NOTE
    return selected, len(lines), truncated


def _truncate_tool_result_payload(value: object) -> object:
    return _truncate_json_value(value, max_string_chars=_MAX_TOOL_STRING_CHARS)


def _truncate_json_value(value: object, *, max_string_chars: int) -> object:
    if isinstance(value, str):
        return _truncate_text(value, max_chars=max_string_chars)
    if isinstance(value, list):
        truncated_items = [
            _truncate_json_value(item, max_string_chars=max_string_chars)
            for item in value[:_MAX_TOOL_COLLECTION_ITEMS]
        ]
        if len(value) > _MAX_TOOL_COLLECTION_ITEMS:
            truncated_items.append(
                {
                    "type": "text",
                    "text": (
                        f"[Truncated {len(value) - _MAX_TOOL_COLLECTION_ITEMS} "
                        "additional items.]"
                    ),
                }
            )
        return truncated_items
    if isinstance(value, dict):
        items = list(value.items())
        truncated = {
            str(key): _truncate_json_value(item, max_string_chars=max_string_chars)
            for key, item in items[:_MAX_TOOL_COLLECTION_ITEMS]
        }
        if len(items) > _MAX_TOOL_COLLECTION_ITEMS:
            truncated["_dari_truncated"] = (
                f"Truncated {len(items) - _MAX_TOOL_COLLECTION_ITEMS} additional keys."
            )
        return truncated
    return value


def _truncate_text(value: str, *, max_chars: int) -> str:
    if len(value) <= max_chars:
        return value
    omitted = len(value) - max_chars
    return f"{value[:max_chars]}{_TRUNCATION_NOTE} [{omitted} characters omitted.]"


def _build_tool_error_result(message: str) -> dict[str, object]:
    return {
        "content": [{"type": "text", "text": message}],
        "details": {"error": message},
    }


def _emit_tool_call_event(
    *,
    request: PiToolExecutionRequest,
    session_id: str | None,
    organization_id: str | None,
    user_id: str | None,
    started_at: float,
    status: str,
    error_type: str | None,
) -> None:
    if session_id is None:
        return
    duration_ms = int((time.monotonic() - started_at) * 1000)
    properties: dict[str, object] = {
        "tool_name": request.tool_name,
        "is_builtin": request.tool_name in _BUILTIN_TOOL_NAMES,
        "duration_ms": duration_ms,
        "status": status,
        "session_id": session_id,
    }
    if error_type is not None:
        properties["error_type"] = error_type
    capture_event(
        "tool.call",
        distinct_id=user_id or session_id,
        organization_id=organization_id,
        properties=properties,
    )
