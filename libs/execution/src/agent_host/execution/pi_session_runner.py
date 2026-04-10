"""Managed Pi session execution backed by a remote sandbox runtime."""

from __future__ import annotations

import hashlib
import io
import json
import shlex
import tarfile
from contextlib import suppress
from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.contracts import (
    PiSandboxSession,
    PiSessionExecutionState,
    PiToolExecutionRequest,
    PreparedSessionExecution,
    SessionTurnEvent,
    SessionTurnResult,
)
from agent_host.db import Version

from .managed_runtime import (
    ManagedRuntimeConfig,
    build_managed_runtime_manifest,
    parse_managed_runtime_config,
)
from .object_store import ObjectStore
from .runtime_environment import SessionRuntimeEnvironmentResolver
from .sandboxes import RuntimeSandbox, RuntimeSandboxProvider

_DARI_DIR = PurePosixPath(".dari")
_PI_RESOURCE_DIR = _DARI_DIR / "agent-resources"
_PI_RUNTIME_DIR = _DARI_DIR / "pi-runtime"
_PI_AGENT_DIR = _DARI_DIR / "pi-agent-host"
_PI_STEP_CACHE_DIR = _DARI_DIR / "pi-step-results"
_PI_TOOL_CACHE_DIR = _DARI_DIR / "pi-tool-results"
_PI_RUNTIME_ARCHIVE = _DARI_DIR / "pi-runtime.tar.gz"
_PI_SOURCE_ARCHIVE = _DARI_DIR / "source.tar.gz"
_PI_RUNTIME_CONFIG = _PI_RESOURCE_DIR / "runtime-config.json"


class SourceBundleResolver(Protocol):
    """Resolve one published source archive by immutable version ID."""

    async def read_source_bundle(self, version_id: str) -> bytes: ...


class DbBackedSourceBundleResolver:
    """Resolve published source bundles via the shared DB and object store."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        object_store: ObjectStore,
        default_bucket: str,
    ) -> None:
        self._session_factory = session_factory
        self._object_store = object_store
        self._default_bucket = default_bucket

    async def read_source_bundle(self, version_id: str) -> bytes:
        async with self._session_factory() as session:
            version = await session.get(Version, version_id)
            if version is None:
                raise RuntimeError(f"Unknown version {version_id!r}.")

            object_key = version.source_bundle_key
            if not object_key:
                raise RuntimeError(
                    f"Version {version_id!r} does not declare a source bundle key."
                )

            bucket = self._default_bucket
            if isinstance(version.source_metadata, dict):
                raw_bucket = version.source_metadata.get("bucket")
                if isinstance(raw_bucket, str) and raw_bucket:
                    bucket = raw_bucket

        archive_chunks: list[bytes] = []
        async for chunk in self._object_store.read_object_chunks(
            bucket=bucket,
            object_key=object_key,
        ):
            archive_chunks.append(chunk)
        return b"".join(archive_chunks)


class PiSessionRunner:
    """Drive the vendored Pi runtime one activity boundary at a time."""

    def __init__(
        self,
        *,
        runtime_root: Path,
        node_executable: str,
        sandbox_provider: RuntimeSandboxProvider,
        source_bundle_resolver: SourceBundleResolver,
        runtime_environment_resolver: SessionRuntimeEnvironmentResolver,
        sandbox_timeout_seconds: int = 1800,
        runner_timeout_seconds: int = 1800,
    ) -> None:
        self._runtime_root = runtime_root
        self._node_executable = node_executable
        self._sandbox_provider = sandbox_provider
        self._source_bundle_resolver = source_bundle_resolver
        self._runtime_environment_resolver = runtime_environment_resolver
        self._sandbox_timeout_seconds = sandbox_timeout_seconds
        self._runner_timeout_seconds = runner_timeout_seconds
        self._runtime_archive_bytes: bytes | None = None

    async def initialize_execution(
        self,
        prepared: PreparedSessionExecution,
        sandbox_session: PiSandboxSession | None = None,
    ) -> PiSessionExecutionState:
        """Create or resume one sandbox and seed the Pi loop state."""
        manifest_sdk = prepared.manifest_json.get("sdk")
        if manifest_sdk != "pi":
            raise RuntimeError(
                f"Managed Pi runtime only supports sdk 'pi', got {manifest_sdk!r}."
            )

        runtime_environment = (
            await self._runtime_environment_resolver.build_for_session(
                prepared.session_id
            )
        )
        sandbox = await self._create_or_resume_sandbox(
            prepared,
            runtime_environment=runtime_environment,
            sandbox_session=sandbox_session,
        )
        try:
            prompt = _render_prompt(prepared.message_parts)
            payload = await self._invoke_runner(
                sandbox,
                {
                    "command": "initialize_session_loop",
                    "cwd": sandbox.workspace_root,
                    "agentDir": _sandbox_path(sandbox.workspace_root, _PI_AGENT_DIR),
                    "prompt": prompt,
                },
                runtime_environment=runtime_environment,
            )
        except Exception:
            with suppress(Exception):
                await sandbox.close()
            raise
        state_json = _require_object(payload, "state")
        return PiSessionExecutionState(
            session_id=prepared.session_id,
            message_id=prepared.message_id,
            attempt=prepared.attempt,
            sandbox_id=sandbox.sandbox_id,
            sandbox_backend_name=sandbox.backend_name,
            loop_state_json=state_json,
            next_command_json={"type": "prepare_prompt"},
        )

    async def run_step(
        self,
        state: PiSessionExecutionState,
    ) -> PiSessionExecutionState:
        """Run one non-tool Pi step in the sandboxed Node runtime."""
        sandbox = await self._connect_sandbox(state.sandbox_id)
        runtime_environment = (
            await self._runtime_environment_resolver.build_for_session(state.session_id)
        )
        payload = await self._load_or_run_step(
            sandbox,
            state=state,
            runtime_environment=runtime_environment,
        )
        result = _require_object(payload, "result")
        loop_state_json = _require_object(result, "state")
        next_action = _require_string(result, "nextAction")
        tool_requests = tuple(
            _build_tool_request(item)
            for item in _require_list(result.get("toolExecutionRequests"))
        )
        terminal_result = _maybe_build_terminal_result(loop_state_json, result)

        pending_tool_requests = state.pending_tool_requests
        if tool_requests:
            pending_tool_requests = tool_requests
        elif next_action != "complete_tool_call":
            pending_tool_requests = ()

        return PiSessionExecutionState(
            session_id=state.session_id,
            message_id=state.message_id,
            attempt=state.attempt,
            sandbox_id=state.sandbox_id,
            sandbox_backend_name=state.sandbox_backend_name,
            loop_state_json=loop_state_json,
            next_command_json={"type": next_action},
            pending_tool_requests=pending_tool_requests,
            terminal_result=terminal_result,
        )

    async def execute_tool_call(
        self,
        state: PiSessionExecutionState,
    ) -> PiSessionExecutionState:
        """Execute exactly one prepared Pi tool call in the sandbox."""
        if state.terminal_result is not None:
            raise RuntimeError(
                "Cannot execute a Pi tool call after terminal completion."
            )
        if not state.pending_tool_requests:
            raise RuntimeError("No pending Pi tool request is available to execute.")

        sandbox = await self._connect_sandbox(state.sandbox_id)
        runtime_environment = (
            await self._runtime_environment_resolver.build_for_session(state.session_id)
        )
        tool_request = state.pending_tool_requests[0]
        payload = await self._load_or_run_tool_call(
            sandbox,
            tool_request=tool_request,
            runtime_environment=runtime_environment,
        )
        result = _require_object(payload, "result")
        is_error = _require_bool(payload, "isError")
        return replace(
            state,
            next_command_json={
                "type": "complete_tool_call",
                "toolCallId": tool_request.tool_call_id,
                "result": result,
                "isError": is_error,
            },
            pending_tool_requests=state.pending_tool_requests[1:],
        )

    async def close_execution(self, sandbox_session: PiSandboxSession) -> None:
        """Close one active Pi sandbox, ignoring already-closed runtimes."""
        with suppress(Exception):
            sandbox = await self._connect_sandbox(sandbox_session.sandbox_id)
            await sandbox.close()

    async def _create_or_resume_sandbox(
        self,
        prepared: PreparedSessionExecution,
        *,
        runtime_environment: dict[str, str],
        sandbox_session: PiSandboxSession | None,
    ) -> RuntimeSandbox:
        managed_runtime = parse_managed_runtime_config(prepared.runtime_metadata_json)
        if managed_runtime.execution_backend != "sandbox":
            raise RuntimeError(
                "Managed Pi runtime currently requires runtime_metadata.agent_host.execution_backend to be 'sandbox'."
            )
        if sandbox_session is not None:
            with suppress(Exception):
                return await self._connect_sandbox(sandbox_session.sandbox_id)

        sandbox = await self._sandbox_provider.create_sandbox(
            session_id=prepared.session_id,
            message_id=prepared.message_id,
            attempt=prepared.attempt,
            envs=runtime_environment,
            metadata={"version_id": prepared.version_id},
            timeout_seconds=self._sandbox_timeout_seconds,
        )
        try:
            await self._prepare_new_sandbox(
                sandbox,
                prepared.version_id,
                managed_runtime=managed_runtime,
            )
        except Exception:
            with suppress(Exception):
                await sandbox.close()
            raise
        return sandbox

    async def _prepare_new_sandbox(
        self,
        sandbox: RuntimeSandbox,
        version_id: str,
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
            _sandbox_path(sandbox.workspace_root, _PI_SOURCE_ARCHIVE),
            await self._source_bundle_resolver.read_source_bundle(version_id),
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
                "-lc",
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
                + " && tar -xzf "
                + shlex.quote(str(_PI_SOURCE_ARCHIVE))
                + " -C . && rm -f "
                + shlex.quote(str(_PI_RUNTIME_ARCHIVE))
                + " "
                + shlex.quote(str(_PI_SOURCE_ARCHIVE)),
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
    ) -> dict[str, object]:
        cache_path = _sandbox_path(
            sandbox.workspace_root,
            _PI_STEP_CACHE_DIR / f"{_step_cache_key(state)}.json",
        )
        cached_payload = await _read_json_cache(sandbox, cache_path)
        if cached_payload is not None:
            return cached_payload

        payload = await self._invoke_runner(
            sandbox,
            {
                "command": "step_session_loop",
                "cwd": sandbox.workspace_root,
                "agentDir": _sandbox_path(sandbox.workspace_root, _PI_AGENT_DIR),
                "state": state.loop_state_json,
                "stepCommand": state.next_command_json,
            },
            runtime_environment=runtime_environment,
        )
        await sandbox.write_file(cache_path, _json_dumps(payload))
        return payload

    async def _load_or_run_tool_call(
        self,
        sandbox: RuntimeSandbox,
        *,
        tool_request: PiToolExecutionRequest,
        runtime_environment: dict[str, str],
    ) -> dict[str, object]:
        cache_path = _sandbox_path(
            sandbox.workspace_root,
            _PI_TOOL_CACHE_DIR / f"{tool_request.tool_call_id}.json",
        )
        cached_payload = await _read_json_cache(sandbox, cache_path)
        if cached_payload is not None:
            return cached_payload

        payload = await self._invoke_runner(
            sandbox,
            {
                "command": "execute_tool_call",
                "cwd": sandbox.workspace_root,
                "agentDir": _sandbox_path(sandbox.workspace_root, _PI_AGENT_DIR),
                "toolRequest": {
                    "toolCallId": tool_request.tool_call_id,
                    "toolName": tool_request.tool_name,
                    "rawArguments": tool_request.raw_arguments,
                    "args": tool_request.args,
                },
            },
            runtime_environment=runtime_environment,
        )
        await sandbox.write_file(cache_path, _json_dumps(payload))
        return payload

    async def _connect_sandbox(self, sandbox_id: str) -> RuntimeSandbox:
        return await self._sandbox_provider.connect_sandbox(
            sandbox_id=sandbox_id,
            timeout_seconds=self._sandbox_timeout_seconds,
        )

    async def _invoke_runner(
        self,
        sandbox: RuntimeSandbox,
        payload: dict[str, object],
        *,
        runtime_environment: dict[str, str],
    ) -> dict[str, object]:
        request_payload = _json_dumps(payload)
        command = (
            "sh",
            "-lc",
            "cd "
            + shlex.quote(str(_PI_RUNTIME_DIR))
            + " && "
            + shlex.quote(self._node_executable)
            + " --import tsx runner.mjs <<'__DARI_PI_REQUEST__'\n"
            + request_payload
            + "\n__DARI_PI_REQUEST__",
        )
        result = await sandbox.run_command(
            command=command,
            envs=runtime_environment,
            timeout_seconds=self._runner_timeout_seconds,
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


def _step_cache_key(state: PiSessionExecutionState) -> str:
    payload = _json_dumps(
        {
            "loop_state_json": state.loop_state_json,
            "next_command_json": state.next_command_json,
        }
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _sandbox_path(workspace_root: str, relative_path: PurePosixPath) -> str:
    return str(PurePosixPath(workspace_root).joinpath(relative_path))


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
        events: tuple[SessionTurnEvent, ...] = ()
        if parts:
            events = (
                SessionTurnEvent(
                    event_type="message.output.delta",
                    data={"type": "text_delta", "text": parts[0]["text"]},
                ),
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
