"""Managed Pi session execution backed by a remote sandbox runtime."""

from __future__ import annotations

import hashlib
import io
import json
import shlex
import tarfile
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

from agent_host.contracts import (
    PiHostRuntimeState,
    PiSandboxSession,
    PiSessionExecutionState,
    PiTurnResumeState,
    PiToolExecutionRequest,
    PreparedSessionExecution,
    SessionTurnEvent,
    SessionTurnResult,
)

from .managed_runtime import (
    ManagedRuntimeConfig,
    build_managed_runtime_manifest,
    parse_managed_runtime_config,
)
from .runtime_environment import SessionRuntimeEnvironmentResolver
from .sandboxes import RuntimeSandbox
from .session_sandboxes import SessionSandboxAcquireResult

_DARI_DIR = PurePosixPath(".dari")
_PI_RESOURCE_DIR = _DARI_DIR / "agent-resources"
_PI_RUNTIME_DIR = _DARI_DIR / "pi-runtime"
_PI_TSX_LOADER = _PI_RUNTIME_DIR / "node_modules" / "tsx" / "dist" / "loader.mjs"
_PI_AGENT_DIR = _DARI_DIR / "pi-agent-host"
_PI_STEP_CACHE_DIR = _DARI_DIR / "pi-step-results"
_PI_TOOL_CACHE_DIR = _DARI_DIR / "pi-tool-results"
_PI_RUNTIME_ARCHIVE = _DARI_DIR / "pi-runtime.tar.gz"
_PI_RUNTIME_CONFIG = _PI_RESOURCE_DIR / "runtime-config.json"
_PI_SESSION_FILE = _DARI_DIR / "pi-session.jsonl"


class SessionSandboxManagerLike(Protocol):
    """Provider-neutral lifecycle manager for one session-owned sandbox."""

    async def acquire_for_prepared_execution(
        self,
        prepared: PreparedSessionExecution,
        *,
        runtime_environment: dict[str, str],
        session_sandbox_id: str | None = None,
        legacy_provider_handle_json: dict[str, Any] | None = None,
    ) -> SessionSandboxAcquireResult:
        """Reconnect or provision the sandbox for one prepared execution."""

    async def acquire_existing_session_sandbox(
        self,
        *,
        session_sandbox_id: str | None,
        session_id: str,
        message_id: str,
        attempt: int,
        runtime_environment: dict[str, str],
        execution_backend_id: str | None = None,
        legacy_provider_handle_json: dict[str, Any] | None = None,
    ) -> SessionSandboxAcquireResult:
        """Reconnect or reprovision one existing session sandbox."""

    async def suspend_session_sandbox(self, session_sandbox_id: str) -> None:
        """Pause one active session sandbox for later resume."""

    async def terminate_session_sandbox(self, session_sandbox_id: str) -> None:
        """Terminate one session sandbox and clear its active handle."""

    async def suspend_legacy_provider_sandbox(
        self,
        *,
        execution_backend_id: str,
        provider_handle_json: dict[str, Any],
    ) -> None:
        """Pause one legacy raw provider sandbox during rollout."""

    async def terminate_legacy_provider_sandbox(
        self,
        *,
        execution_backend_id: str,
        provider_handle_json: dict[str, Any],
    ) -> None:
        """Terminate one legacy raw provider sandbox during rollout."""


@dataclass(frozen=True, slots=True)
class PiSessionBoundaryResult:
    """One runner boundary plus durable session-file contents."""

    state: PiSessionExecutionState
    session_file_text: str | None
    events: tuple[SessionTurnEvent, ...] = ()
    provider_request_payload: object | None = None


class PiSessionRunner:
    """Drive the managed Pi runtime one activity boundary at a time."""

    def __init__(
        self,
        *,
        runtime_root: Path,
        node_executable: str,
        session_sandbox_manager: SessionSandboxManagerLike,
        runtime_environment_resolver: SessionRuntimeEnvironmentResolver,
        sandbox_timeout_seconds: int = 1800,
        runner_timeout_seconds: int = 1800,
    ) -> None:
        self._runtime_root = runtime_root
        self._node_executable = node_executable
        self._session_sandbox_manager = session_sandbox_manager
        self._runtime_environment_resolver = runtime_environment_resolver
        self._sandbox_timeout_seconds = sandbox_timeout_seconds
        self._runner_timeout_seconds = runner_timeout_seconds
        self._runtime_archive_bytes: bytes | None = None

    async def initialize_execution(
        self,
        prepared: PreparedSessionExecution,
        sandbox_session: PiSandboxSession | None = None,
        session_file_text: str | None = None,
    ) -> PiSessionBoundaryResult:
        """Create or resume one sandbox and seed the Pi loop state."""
        manifest_sdk = prepared.manifest_json.get(
            "harness"
        ) or prepared.manifest_json.get("sdk")
        if manifest_sdk != "pi":
            raise RuntimeError(
                f"Managed Pi runtime only supports sdk 'pi', got {manifest_sdk!r}."
            )

        runtime_environment = (
            await self._runtime_environment_resolver.build_for_session(
                prepared.session_id
            )
        )
        managed_runtime = parse_managed_runtime_config(
            prepared.version_runtime_metadata_json
        )
        if managed_runtime.execution_backend != "sandbox":
            raise RuntimeError(
                "Managed Pi runtime currently requires runtime_metadata.agent_host.execution_backend to be 'sandbox'."
            )
        sandbox_acquisition = await self._create_or_resume_sandbox(
            prepared,
            runtime_environment=runtime_environment,
            sandbox_session=sandbox_session,
        )
        sandbox = sandbox_acquisition.sandbox
        try:
            if sandbox_acquisition.provisioned:
                await self._prepare_new_sandbox(
                    sandbox,
                    managed_runtime=managed_runtime,
                )
            prompt = _render_prompt(prepared.message_parts)
            payload = await self._invoke_runner(
                sandbox,
                _with_session_file_text(
                    {
                        "command": "initialize_session_loop",
                        "cwd": sandbox.workspace_root,
                        "agentDir": _sandbox_path(
                            sandbox.workspace_root,
                            _PI_AGENT_DIR,
                        ),
                        "prompt": prompt,
                    },
                    session_file_text=session_file_text,
                ),
                runtime_environment=runtime_environment,
            )
        except Exception:
            with suppress(Exception):
                await self._session_sandbox_manager.terminate_session_sandbox(
                    sandbox_acquisition.session_sandbox_id
                )
            raise
        state_json = _require_object(payload, "state")
        return PiSessionBoundaryResult(
            state=PiSessionExecutionState(
                session_id=prepared.session_id,
                message_id=prepared.message_id,
                attempt=prepared.attempt,
                host_runtime_state=PiHostRuntimeState(
                    session_sandbox_id=sandbox_acquisition.session_sandbox_id,
                    version_runtime_metadata_json=(
                        prepared.version_runtime_metadata_json
                    ),
                ),
                pi_turn_state=PiTurnResumeState(
                    pi_loop_state_json=state_json,
                    pi_next_command_json={"type": "prepare_prompt"},
                ),
            ),
            session_file_text=_maybe_require_string(payload, "sessionFileText"),
        )

    async def run_step(
        self,
        state: PiSessionExecutionState,
        session_file_text: str | None = None,
    ) -> PiSessionBoundaryResult:
        """Run one non-tool Pi step in the sandboxed Node runtime."""
        runtime_environment = (
            await self._runtime_environment_resolver.build_for_session(state.session_id)
        )
        sandbox_acquisition = await self._connect_or_recreate_sandbox(
            state,
            runtime_environment=runtime_environment,
            session_file_text=session_file_text,
        )
        sandbox = sandbox_acquisition.sandbox
        if sandbox_acquisition.provisioned:
            managed_runtime = parse_managed_runtime_config(
                state.host_runtime_state.version_runtime_metadata_json
            )
            if managed_runtime.execution_backend != "sandbox":
                raise RuntimeError(
                    "Managed Pi runtime currently requires runtime_metadata.agent_host.execution_backend to be 'sandbox'."
                )
            try:
                await self._prepare_new_sandbox(
                    sandbox,
                    managed_runtime=managed_runtime,
                )
            except Exception:
                with suppress(Exception):
                    await self._session_sandbox_manager.terminate_session_sandbox(
                        sandbox_acquisition.session_sandbox_id
                    )
                raise
        payload = await self._load_or_run_step(
            sandbox,
            state=state,
            runtime_environment=runtime_environment,
            session_file_text=session_file_text,
        )
        result = _require_object(payload, "result")
        pi_loop_state_json = _require_object(result, "state")
        next_action = _require_string(result, "nextAction")
        tool_requests = tuple(
            _build_tool_request(item)
            for item in _require_list(result.get("toolExecutionRequests"))
        )
        terminal_turn_result = _maybe_build_terminal_result(pi_loop_state_json, result)

        pi_turn_state = state.pi_turn_state
        host_runtime_state = state.host_runtime_state
        pending_tool_execution_requests = pi_turn_state.pending_tool_execution_requests
        if tool_requests:
            pending_tool_execution_requests = tool_requests
        elif next_action != "complete_tool_call":
            pending_tool_execution_requests = ()

        return PiSessionBoundaryResult(
            state=PiSessionExecutionState(
                session_id=state.session_id,
                message_id=state.message_id,
                attempt=state.attempt,
                host_runtime_state=PiHostRuntimeState(
                    session_sandbox_id=sandbox_acquisition.session_sandbox_id,
                    version_runtime_metadata_json=(
                        host_runtime_state.version_runtime_metadata_json
                    ),
                    sandbox_id=None,
                    backend_name=None,
                    execution_backend_id=None,
                ),
                pi_turn_state=PiTurnResumeState(
                    pi_loop_state_json=pi_loop_state_json,
                    pi_next_command_json={"type": next_action},
                    pending_tool_execution_requests=pending_tool_execution_requests,
                ),
                terminal_turn_result=terminal_turn_result,
            ),
            session_file_text=_maybe_require_string(payload, "sessionFileText"),
            events=_build_boundary_events(result, tool_requests),
            provider_request_payload=result.get("providerRequestPayload"),
        )

    async def execute_tool_call(
        self,
        state: PiSessionExecutionState,
        session_file_text: str | None = None,
    ) -> PiSessionBoundaryResult:
        """Execute exactly one prepared Pi tool call in the sandbox."""
        if state.terminal_turn_result is not None:
            raise RuntimeError(
                "Cannot execute a Pi tool call after terminal completion."
            )
        if not state.pi_turn_state.pending_tool_execution_requests:
            raise RuntimeError("No pending Pi tool request is available to execute.")

        runtime_environment = (
            await self._runtime_environment_resolver.build_for_session(state.session_id)
        )
        sandbox_acquisition = await self._connect_or_recreate_sandbox(
            state,
            runtime_environment=runtime_environment,
            session_file_text=session_file_text,
        )
        sandbox = sandbox_acquisition.sandbox
        if sandbox_acquisition.provisioned:
            managed_runtime = parse_managed_runtime_config(
                state.host_runtime_state.version_runtime_metadata_json
            )
            if managed_runtime.execution_backend != "sandbox":
                raise RuntimeError(
                    "Managed Pi runtime currently requires runtime_metadata.agent_host.execution_backend to be 'sandbox'."
                )
            try:
                await self._prepare_new_sandbox(
                    sandbox,
                    managed_runtime=managed_runtime,
                )
            except Exception:
                with suppress(Exception):
                    await self._session_sandbox_manager.terminate_session_sandbox(
                        sandbox_acquisition.session_sandbox_id
                    )
                raise
        tool_request = state.pi_turn_state.pending_tool_execution_requests[0]
        payload = await self._load_or_run_tool_call(
            sandbox,
            state=state,
            tool_request=tool_request,
            runtime_environment=runtime_environment,
            session_file_text=session_file_text,
        )
        result = _require_object(payload, "result")
        is_error = _require_bool(payload, "isError")
        return PiSessionBoundaryResult(
            state=replace(
                state,
                host_runtime_state=replace(
                    state.host_runtime_state,
                    session_sandbox_id=sandbox_acquisition.session_sandbox_id,
                    sandbox_id=None,
                    backend_name=None,
                    execution_backend_id=None,
                ),
                pi_turn_state=replace(
                    state.pi_turn_state,
                    pi_next_command_json={
                        "type": "complete_tool_call",
                        "toolCallId": tool_request.tool_call_id,
                        "result": result,
                        "isError": is_error,
                    },
                    pending_tool_execution_requests=(
                        state.pi_turn_state.pending_tool_execution_requests[1:]
                    ),
                ),
            ),
            session_file_text=_maybe_require_string(payload, "sessionFileText"),
        )

    async def close_execution(self, sandbox_session: PiSandboxSession) -> None:
        """Close one active Pi sandbox, ignoring already-closed runtimes."""
        with suppress(Exception):
            if sandbox_session.session_sandbox_id is not None:
                await self._session_sandbox_manager.suspend_session_sandbox(
                    sandbox_session.session_sandbox_id
                )
                return

            legacy_execution_backend_id = (
                _legacy_execution_backend_id_from_sandbox_session(sandbox_session)
            )
            legacy_provider_handle_json = _legacy_provider_handle_from_sandbox_session(
                sandbox_session
            )
            if (
                legacy_execution_backend_id is not None
                and legacy_provider_handle_json is not None
            ):
                await self._session_sandbox_manager.suspend_legacy_provider_sandbox(
                    execution_backend_id=legacy_execution_backend_id,
                    provider_handle_json=legacy_provider_handle_json,
                )

    async def _create_or_resume_sandbox(
        self,
        prepared: PreparedSessionExecution,
        *,
        runtime_environment: dict[str, str],
        sandbox_session: PiSandboxSession | None,
    ) -> SessionSandboxAcquireResult:
        return await self._session_sandbox_manager.acquire_for_prepared_execution(
            prepared,
            runtime_environment=runtime_environment,
            session_sandbox_id=(
                None if sandbox_session is None else sandbox_session.session_sandbox_id
            ),
            legacy_provider_handle_json=(
                None
                if sandbox_session is None
                else _legacy_provider_handle_from_sandbox_session(sandbox_session)
            ),
        )

    async def _prepare_new_sandbox(
        self,
        sandbox: RuntimeSandbox,
        *,
        managed_runtime: ManagedRuntimeConfig,
    ) -> None:
        await sandbox.make_dir(_sandbox_path(sandbox.workspace_root, _DARI_DIR))
        await sandbox.make_dir(_sandbox_path(sandbox.workspace_root, _PI_RESOURCE_DIR))
        await sandbox.write_file(
            _sandbox_path(sandbox.workspace_root, _PI_RUNTIME_ARCHIVE),
            self._build_runtime_archive_bytes(),
        )
        await sandbox.write_file(
            _sandbox_path(sandbox.workspace_root, _PI_RUNTIME_CONFIG),
            _json_dumps(build_managed_runtime_manifest(managed_runtime)),
        )
        for resource_file in managed_runtime.resource_files:
            await sandbox.write_file(
                _sandbox_path(
                    sandbox.workspace_root,
                    _PI_RESOURCE_DIR / PurePosixPath(resource_file.relative_path),
                ),
                resource_file.content,
            )
        await self._run_checked_command(
            sandbox,
            command=(
                "sh",
                "-c",
                "mkdir -p "
                + " ".join(
                    shlex.quote(str(path))
                    for path in (
                        _PI_AGENT_DIR,
                        _PI_STEP_CACHE_DIR,
                        _PI_TOOL_CACHE_DIR,
                    )
                )
                + " && tar -xzf "
                + shlex.quote(str(_PI_RUNTIME_ARCHIVE))
                + " -C "
                + shlex.quote(str(_DARI_DIR))
                + " && rm -f "
                + shlex.quote(str(_PI_RUNTIME_ARCHIVE)),
            ),
            envs={},
            timeout_seconds=self._runner_timeout_seconds,
            failure_label="Pi sandbox bootstrap failed",
        )

    async def _load_or_run_step(
        self,
        sandbox: RuntimeSandbox,
        *,
        state: PiSessionExecutionState,
        runtime_environment: dict[str, str],
        session_file_text: str | None,
    ) -> dict[str, object]:
        cache_path = _sandbox_path(
            sandbox.workspace_root,
            _PI_STEP_CACHE_DIR / f"{_step_cache_key(state, session_file_text)}.json",
        )
        cached_payload = await _read_json_cache(sandbox, cache_path)
        if cached_payload is not None:
            return cached_payload

        payload = await self._invoke_runner(
            sandbox,
            _with_session_file_text(
                cast_payload(
                    {
                        "command": "step_session_loop",
                        "cwd": sandbox.workspace_root,
                        "agentDir": _sandbox_path(
                            sandbox.workspace_root,
                            _PI_AGENT_DIR,
                        ),
                        "state": state.pi_turn_state.pi_loop_state_json,
                        "stepCommand": state.pi_turn_state.pi_next_command_json,
                    }
                ),
                session_file_text=session_file_text,
            ),
            runtime_environment=runtime_environment,
        )
        await sandbox.write_file(cache_path, _json_dumps(payload))
        return payload

    async def _load_or_run_tool_call(
        self,
        sandbox: RuntimeSandbox,
        *,
        state: PiSessionExecutionState,
        tool_request: PiToolExecutionRequest,
        runtime_environment: dict[str, str],
        session_file_text: str | None,
    ) -> dict[str, object]:
        cache_path = _sandbox_path(
            sandbox.workspace_root,
            _PI_TOOL_CACHE_DIR
            / f"{_tool_cache_key(state, tool_request, session_file_text)}.json",
        )
        cached_payload = await _read_json_cache(sandbox, cache_path)
        if cached_payload is not None:
            return cached_payload

        payload = await self._invoke_runner(
            sandbox,
            _with_session_file_text(
                cast_payload(
                    {
                        "command": "execute_tool_call",
                        "cwd": sandbox.workspace_root,
                        "agentDir": _sandbox_path(
                            sandbox.workspace_root,
                            _PI_AGENT_DIR,
                        ),
                        "toolRequest": {
                            "toolCallId": tool_request.tool_call_id,
                            "toolName": tool_request.tool_name,
                            "rawArguments": tool_request.raw_arguments,
                            "args": tool_request.args,
                        },
                    }
                ),
                session_file_text=session_file_text,
            ),
            runtime_environment=runtime_environment,
        )
        await sandbox.write_file(cache_path, _json_dumps(payload))
        return payload

    async def _connect_or_recreate_sandbox(
        self,
        state: PiSessionExecutionState,
        *,
        runtime_environment: dict[str, str],
        session_file_text: str | None,
    ) -> SessionSandboxAcquireResult:
        del session_file_text
        return await self._session_sandbox_manager.acquire_existing_session_sandbox(
            session_sandbox_id=state.host_runtime_state.session_sandbox_id,
            session_id=state.session_id,
            message_id=state.message_id,
            attempt=state.attempt,
            runtime_environment=runtime_environment,
            execution_backend_id=state.host_runtime_state.execution_backend_id,
            legacy_provider_handle_json=_legacy_provider_handle_from_host_runtime_state(
                state.host_runtime_state
            ),
        )

    async def _invoke_runner(
        self,
        sandbox: RuntimeSandbox,
        payload: dict[str, object],
        *,
        runtime_environment: dict[str, str],
    ) -> dict[str, object]:
        request_payload = _json_dumps(payload) + "\n"
        command = (
            self._node_executable,
            "--import",
            _sandbox_path(sandbox.workspace_root, _PI_TSX_LOADER),
            _sandbox_path(
                sandbox.workspace_root,
                _PI_RUNTIME_DIR / "runner.mjs",
            ),
        )
        result = await sandbox.run_command(
            command=command,
            envs=runtime_environment,
            timeout_seconds=self._runner_timeout_seconds,
            stdin_text=request_payload,
        )
        stdout_text = result.stdout.strip()
        stderr_text = result.stderr.strip()
        if not stdout_text:
            raise RuntimeError(
                "Pi runner returned no JSON payload."
                + (f" stderr: {stderr_text}" if stderr_text else "")
                + (f" error: {result.error}" if result.error else "")
            )

        try:
            decoded = json.loads(stdout_text)
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                "Pi runner returned invalid JSON."
                + (f" stderr: {stderr_text}" if stderr_text else "")
            ) from exc

        if not isinstance(decoded, dict):
            raise RuntimeError("Pi runner JSON payload must be an object.")

        if decoded.get("ok") is True:
            return decoded

        error = decoded.get("error")
        if isinstance(error, dict) and isinstance(error.get("message"), str):
            raise RuntimeError(error["message"])
        raise RuntimeError(
            "Pi runner failed."
            + (f" stderr: {stderr_text}" if stderr_text else "")
            + (f" error: {result.error}" if result.error else "")
        )

    async def _run_checked_command(
        self,
        sandbox: RuntimeSandbox,
        *,
        command: tuple[str, ...],
        envs: dict[str, str],
        timeout_seconds: float,
        failure_label: str,
    ) -> None:
        result = await sandbox.run_command(
            command=command,
            envs=envs,
            timeout_seconds=timeout_seconds,
        )
        if result.exit_code == 0 and result.error is None:
            return

        stderr_text = result.stderr.strip()
        raise RuntimeError(
            f"{failure_label}."
            + (f" stderr: {stderr_text}" if stderr_text else "")
            + (f" error: {result.error}" if result.error else "")
        )

    def _build_runtime_archive_bytes(self) -> bytes:
        if self._runtime_archive_bytes is not None:
            return self._runtime_archive_bytes

        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
            archive.add(self._runtime_root, arcname=_PI_RUNTIME_DIR.name)
        self._runtime_archive_bytes = buffer.getvalue()
        return self._runtime_archive_bytes


def _render_prompt(message_parts: list[dict[str, object]]) -> str:
    text_chunks: list[str] = []
    for part in message_parts:
        part_type = part.get("type")
        if part_type == "text":
            text = part.get("text")
            if isinstance(text, str) and text:
                text_chunks.append(text)
            continue
        raise RuntimeError(
            f"Managed Pi runtime currently supports only text inputs, got part type {part_type!r}."
        )

    return "\n\n".join(chunk.strip() for chunk in text_chunks if chunk.strip())


def _step_cache_key(
    state: PiSessionExecutionState,
    session_file_text: str | None,
) -> str:
    payload = _json_dumps(
        {
            "session_id": state.session_id,
            "message_id": state.message_id,
            "attempt": state.attempt,
            "pi_loop_state_json": state.pi_turn_state.pi_loop_state_json,
            "pi_next_command_json": state.pi_turn_state.pi_next_command_json,
            "session_file_sha256": _text_sha256(session_file_text),
        }
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _sandbox_path(workspace_root: str, relative_path: PurePosixPath) -> str:
    return str(PurePosixPath(workspace_root).joinpath(relative_path))


def _legacy_provider_handle_from_sandbox_session(
    sandbox_session: PiSandboxSession,
) -> dict[str, str] | None:
    if sandbox_session.sandbox_id is None:
        return None
    return {
        "sandbox_id": sandbox_session.sandbox_id,
        "backend_name": sandbox_session.backend_name or "e2b",
    }


def _legacy_execution_backend_id_from_sandbox_session(
    sandbox_session: PiSandboxSession,
) -> str | None:
    return sandbox_session.execution_backend_id


def _legacy_provider_handle_from_host_runtime_state(
    host_runtime_state: PiHostRuntimeState,
) -> dict[str, str] | None:
    if host_runtime_state.sandbox_id is None:
        return None
    return {
        "sandbox_id": host_runtime_state.sandbox_id,
        "backend_name": host_runtime_state.backend_name or "e2b",
    }


def _tool_cache_key(
    state: PiSessionExecutionState,
    tool_request: PiToolExecutionRequest,
    session_file_text: str | None,
) -> str:
    payload = _json_dumps(
        {
            "session_id": state.session_id,
            "message_id": state.message_id,
            "attempt": state.attempt,
            "tool_call_id": tool_request.tool_call_id,
            "session_file_sha256": _text_sha256(session_file_text),
        }
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _text_sha256(value: str | None) -> str | None:
    if value is None:
        return None
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


async def _read_json_cache(
    sandbox: RuntimeSandbox,
    path: str,
) -> dict[str, object] | None:
    if not await sandbox.path_exists(path):
        return None

    try:
        payload = await sandbox.read_file(path)
    except Exception:
        return None

    try:
        decoded = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(decoded, dict):
        return None
    return decoded


def _json_dumps(payload: object) -> str:
    return json.dumps(payload, separators=(",", ":"), sort_keys=True)


def cast_payload(payload: dict[str, Any]) -> dict[str, object]:
    return payload


def _with_session_file_text(
    payload: dict[str, object],
    *,
    session_file_text: str | None,
) -> dict[str, object]:
    if session_file_text is None:
        return payload

    wrapped = dict(payload)
    wrapped["sessionFileText"] = session_file_text
    return wrapped


def _maybe_build_terminal_result(
    state_json: dict[str, object],
    result_json: dict[str, object],
) -> SessionTurnResult | None:
    terminal_status = state_json.get("terminalStatus")
    if terminal_status not in {"completed", "failed"}:
        return None

    terminal_messages = _require_list(result_json.get("terminalMessages"))
    assistant_message = _find_last_assistant_message(terminal_messages)
    if terminal_status == "completed":
        parts = _extract_text_output_parts(assistant_message)
        events = tuple(
            SessionTurnEvent(
                event_type="message.output.delta",
                data={"type": "text_delta", "text": part["text"]},
            )
            for part in parts
        )
        return SessionTurnResult(
            status="completed",
            output={"parts": parts},
            events=events,
        )

    error_message = _extract_error_message(assistant_message)
    return SessionTurnResult(
        status="failed",
        output={"error": {"message": error_message}},
    )


def _find_last_assistant_message(messages: list[object]) -> dict[str, object] | None:
    for message in reversed(messages):
        if isinstance(message, dict) and message.get("role") == "assistant":
            return message
    return None


def _extract_text_output_parts(
    assistant_message: dict[str, object] | None,
) -> list[dict[str, object]]:
    if assistant_message is None:
        return []
    content = assistant_message.get("content")
    if not isinstance(content, list):
        return []

    parts: list[dict[str, object]] = []
    for item in content:
        if (
            isinstance(item, dict)
            and item.get("type") == "text"
            and isinstance(item.get("text"), str)
        ):
            parts.append({"type": "text", "text": item["text"]})
    return parts


def _extract_error_message(assistant_message: dict[str, object] | None) -> str:
    if assistant_message is not None:
        error_message = assistant_message.get("errorMessage")
        if isinstance(error_message, str) and error_message:
            return error_message
        parts = _extract_text_output_parts(assistant_message)
        if parts:
            text = parts[0].get("text")
            if isinstance(text, str) and text:
                return text
    return "Pi session execution failed."


def _build_tool_request(payload: object) -> PiToolExecutionRequest:
    if not isinstance(payload, dict):
        raise RuntimeError("Pi tool execution request must be an object.")
    return PiToolExecutionRequest(
        tool_call_id=_require_string(payload, "toolCallId"),
        tool_name=_require_string(payload, "toolName"),
        raw_arguments=payload.get("rawArguments"),
        args=payload.get("args"),
    )


def _build_boundary_events(
    result_json: dict[str, object],
    tool_requests: tuple[PiToolExecutionRequest, ...],
) -> tuple[SessionTurnEvent, ...]:
    events: list[SessionTurnEvent] = []

    for tool_request in tool_requests:
        events.append(
            SessionTurnEvent(
                event_type="tool.call.prepared",
                data={
                    "tool_call_id": tool_request.tool_call_id,
                    "tool_name": tool_request.tool_name,
                    "raw_arguments": tool_request.raw_arguments,
                    "args": tool_request.args,
                },
            )
        )

    for event in _require_list(result_json.get("coreEvents")):
        events.extend(_normalize_core_event(event))
    for event in _require_list(result_json.get("sessionEvents")):
        events.extend(_normalize_session_event(event))
    for op in _require_list(result_json.get("sessionOps")):
        events.extend(_normalize_session_op(op))

    return tuple(events)


def _normalize_core_event(payload: object) -> tuple[SessionTurnEvent, ...]:
    if not isinstance(payload, dict):
        return ()

    event_type = payload.get("type")
    if not isinstance(event_type, str):
        return ()

    if event_type == "turn_start":
        return (SessionTurnEvent(event_type="assistant.turn.start", data={}),)

    if event_type == "turn_end":
        return (
            SessionTurnEvent(
                event_type="assistant.turn.end",
                data={
                    "message": payload.get("message"),
                    "tool_results": payload.get("toolResults"),
                },
            ),
        )

    if event_type == "message_start":
        return (
            SessionTurnEvent(
                event_type=_message_lifecycle_event_type(
                    payload.get("message"),
                    phase="start",
                ),
                data={"message": payload.get("message")},
            ),
        )

    if event_type == "message_update":
        assistant_event = payload.get("assistantMessageEvent")
        if (
            isinstance(assistant_event, dict)
            and assistant_event.get("type") == "text_delta"
            and isinstance(assistant_event.get("delta"), str)
        ):
            return (
                SessionTurnEvent(
                    event_type="message.output.delta",
                    data={
                        "type": "text_delta",
                        "text": assistant_event["delta"],
                    },
                ),
            )
        if (
            isinstance(assistant_event, dict)
            and assistant_event.get("type") == "thinking_delta"
            and isinstance(assistant_event.get("delta"), str)
        ):
            return (
                SessionTurnEvent(
                    event_type="assistant.thinking.delta",
                    data={
                        "type": "thinking_delta",
                        "text": assistant_event["delta"],
                    },
                ),
            )

        return (
            SessionTurnEvent(
                event_type="assistant.message.update",
                data={
                    "message": payload.get("message"),
                    "assistant_message_event": assistant_event,
                },
            ),
        )

    if event_type == "message_end":
        return (
            SessionTurnEvent(
                event_type=_message_lifecycle_event_type(
                    payload.get("message"),
                    phase="end",
                ),
                data={"message": payload.get("message")},
            ),
        )

    if event_type == "tool_execution_start":
        return (
            SessionTurnEvent(
                event_type="tool.execution.start",
                data={
                    "tool_call_id": payload.get("toolCallId"),
                    "tool_name": payload.get("toolName"),
                    "args": payload.get("args"),
                },
            ),
        )

    if event_type == "tool_execution_update":
        return (
            SessionTurnEvent(
                event_type="tool.execution.update",
                data={
                    "tool_call_id": payload.get("toolCallId"),
                    "tool_name": payload.get("toolName"),
                    "args": payload.get("args"),
                    "partial_result": payload.get("partialResult"),
                },
            ),
        )

    if event_type == "tool_execution_end":
        return (
            SessionTurnEvent(
                event_type="tool.execution.end",
                data={
                    "tool_call_id": payload.get("toolCallId"),
                    "tool_name": payload.get("toolName"),
                    "result": payload.get("result"),
                    "is_error": payload.get("isError"),
                },
            ),
        )

    return (
        SessionTurnEvent(
            event_type=f"pi.core.{event_type}",
            data={"raw": payload},
        ),
    )


def _normalize_session_event(payload: object) -> tuple[SessionTurnEvent, ...]:
    if not isinstance(payload, dict):
        return ()

    event_type = payload.get("type")
    if not isinstance(event_type, str):
        return ()

    normalized_types = {
        "queue_update": "session.queue.updated",
        "compaction_start": "session.compaction.start",
        "compaction_end": "session.compaction.end",
        "auto_retry_start": "session.auto_retry.start",
        "auto_retry_end": "session.auto_retry.end",
    }
    normalized_type = normalized_types.get(event_type, f"pi.session.{event_type}")
    return (
        SessionTurnEvent(
            event_type=normalized_type,
            data=_normalize_event_payload(payload),
        ),
    )


def _normalize_session_op(payload: object) -> tuple[SessionTurnEvent, ...]:
    if not isinstance(payload, dict):
        return ()

    op_type = payload.get("type")
    if not isinstance(op_type, str):
        return ()

    if op_type == "append_message":
        message = payload.get("message")
        return (
            SessionTurnEvent(
                event_type=_session_message_persisted_event_type(message),
                data={"message": message},
            ),
        )

    if op_type == "append_custom_message":
        return (
            SessionTurnEvent(
                event_type="session.custom_message.persisted",
                data={
                    "custom_type": payload.get("customType"),
                    "content": payload.get("content"),
                    "display": payload.get("display"),
                    "details": payload.get("details"),
                },
            ),
        )

    if op_type == "append_compaction":
        return (
            SessionTurnEvent(
                event_type="session.compaction.persisted",
                data={
                    "summary": payload.get("summary"),
                    "first_kept_entry_id": payload.get("firstKeptEntryId"),
                    "tokens_before": payload.get("tokensBefore"),
                    "details": payload.get("details"),
                    "from_extension": payload.get("fromExtension"),
                },
            ),
        )

    return (
        SessionTurnEvent(
            event_type=f"pi.session_op.{op_type}",
            data={"raw": payload},
        ),
    )


def _message_lifecycle_event_type(message: object, *, phase: str) -> str:
    role = _message_role(message)
    if role == "assistant":
        return f"assistant.message.{phase}"
    if role == "toolResult":
        return f"tool.result.{phase}"
    if role == "custom":
        return f"custom.message.{phase}"
    if role == "user":
        return f"user.message.{phase}"
    return f"message.{phase}"


def _session_message_persisted_event_type(message: object) -> str:
    role = _message_role(message)
    if role == "custom":
        return "session.custom_message.persisted"
    if role == "toolResult":
        return "session.tool_result.persisted"
    return "session.message.persisted"


def _message_role(message: object) -> str | None:
    if not isinstance(message, dict):
        return None
    role = message.get("role")
    if isinstance(role, str):
        return role
    return None


def _normalize_event_payload(payload: dict[str, object]) -> dict[str, object]:
    normalized = dict(payload)
    normalized.pop("type", None)
    return normalized


def _require_object(payload: object, key: str) -> dict[str, object]:
    if not isinstance(payload, dict):
        raise RuntimeError("Expected JSON object payload from Pi runner.")
    value = payload.get(key)
    if not isinstance(value, dict):
        raise RuntimeError(f"Expected Pi runner field {key!r} to be an object.")
    return value


def _require_string(payload: dict[str, object], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str):
        raise RuntimeError(f"Expected Pi runner field {key!r} to be a string.")
    return value


def _maybe_require_string(payload: dict[str, object], key: str) -> str | None:
    value = payload.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise RuntimeError(
            f"Expected Pi runner field {key!r} to be a string when present."
        )
    return value


def _require_bool(payload: dict[str, object], key: str) -> bool:
    value = payload.get(key)
    if not isinstance(value, bool):
        raise RuntimeError(f"Expected Pi runner field {key!r} to be a boolean.")
    return value


def _require_list(payload: object) -> list[object]:
    if payload is None:
        return []
    if not isinstance(payload, list):
        raise RuntimeError("Expected Pi runner payload to be a list.")
    return payload
