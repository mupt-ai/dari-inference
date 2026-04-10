"""Managed Pi session execution backed by the vendored Node runtime."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
from dataclasses import replace
from pathlib import Path

from agent_host.contracts import (
    PiSessionExecutionState,
    PiToolExecutionRequest,
    PreparedSessionExecution,
    SessionTurnEvent,
    SessionTurnResult,
)

from .object_store import ObjectStore
from .runtime_environment import SessionRuntimeEnvironmentResolver
from .source_snapshots import extract_source_snapshot_archive


class PiSessionRunner:
    """Drive the vendored Pi runtime one activity boundary at a time."""

    def __init__(
        self,
        *,
        runtime_root: Path,
        workspace_root: Path,
        node_executable: str,
        object_store: ObjectStore,
        source_snapshot_bucket: str,
        runtime_environment_resolver: SessionRuntimeEnvironmentResolver,
        runner_timeout_seconds: int = 1800,
    ) -> None:
        self._runtime_root = runtime_root
        self._workspace_root = workspace_root
        self._node_executable = node_executable
        self._object_store = object_store
        self._source_snapshot_bucket = source_snapshot_bucket
        self._runtime_environment_resolver = runtime_environment_resolver
        self._runner_timeout_seconds = runner_timeout_seconds

    async def initialize_execution(
        self,
        prepared: PreparedSessionExecution,
    ) -> PiSessionExecutionState:
        """Create a workspace, resolve runtime env, and seed the Pi loop state."""
        manifest_sdk = prepared.manifest_json.get("sdk")
        if manifest_sdk != "pi":
            raise RuntimeError(
                f"Managed Pi runtime only supports sdk 'pi', got {manifest_sdk!r}."
            )

        workspace_path = await self._ensure_workspace(prepared)
        agent_dir_path = workspace_path / ".dari" / "pi-agent-host"
        runtime_environment = (
            await self._runtime_environment_resolver.build_for_session(
                prepared.session_id
            )
        )
        prompt = _render_prompt(prepared.message_parts)
        payload = await self._invoke_runner(
            {
                "command": "initialize_session_loop",
                "cwd": str(workspace_path),
                "agentDir": str(agent_dir_path),
                "prompt": prompt,
            },
            runtime_environment=runtime_environment,
        )
        state_json = _require_object(payload, "state")
        return PiSessionExecutionState(
            session_id=prepared.session_id,
            message_id=prepared.message_id,
            attempt=prepared.attempt,
            workspace_path=str(workspace_path),
            agent_dir_path=str(agent_dir_path),
            runtime_environment=runtime_environment,
            loop_state_json=state_json,
            next_command_json={"type": "prepare_prompt"},
        )

    async def run_step(
        self,
        state: PiSessionExecutionState,
    ) -> PiSessionExecutionState:
        """Run one non-tool Pi step in the Node runtime."""
        payload = await self._invoke_runner(
            {
                "command": "step_session_loop",
                "cwd": state.workspace_path,
                "agentDir": state.agent_dir_path,
                "state": state.loop_state_json,
                "stepCommand": state.next_command_json,
            },
            runtime_environment=state.runtime_environment,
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

        next_command_json: dict[str, object]
        if terminal_result is not None:
            next_command_json = {"type": next_action}
        else:
            next_command_json = {"type": next_action}

        return PiSessionExecutionState(
            session_id=state.session_id,
            message_id=state.message_id,
            attempt=state.attempt,
            workspace_path=state.workspace_path,
            agent_dir_path=state.agent_dir_path,
            runtime_environment=state.runtime_environment,
            loop_state_json=loop_state_json,
            next_command_json=next_command_json,
            pending_tool_requests=pending_tool_requests,
            terminal_result=terminal_result,
        )

    async def execute_tool_call(
        self,
        state: PiSessionExecutionState,
    ) -> PiSessionExecutionState:
        """Execute exactly one prepared Pi tool call externally to the step loop."""
        if state.terminal_result is not None:
            raise RuntimeError(
                "Cannot execute a Pi tool call after terminal completion."
            )
        if not state.pending_tool_requests:
            raise RuntimeError("No pending Pi tool request is available to execute.")

        tool_request = state.pending_tool_requests[0]
        payload = await self._invoke_runner(
            {
                "command": "execute_tool_call",
                "cwd": state.workspace_path,
                "agentDir": state.agent_dir_path,
                "toolRequest": {
                    "toolCallId": tool_request.tool_call_id,
                    "toolName": tool_request.tool_name,
                    "rawArguments": tool_request.raw_arguments,
                    "args": tool_request.args,
                },
            },
            runtime_environment=state.runtime_environment,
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

    async def _ensure_workspace(self, prepared: PreparedSessionExecution) -> Path:
        workspace_path = self._workspace_root / prepared.session_id
        marker_path = (
            workspace_path / ".dari" / "pi-agent-host" / "source-bundle-key.txt"
        )
        expected_key = prepared.source_bundle_key

        if marker_path.exists():
            if marker_path.read_text(encoding="utf-8").strip() == expected_key:
                return workspace_path
            shutil.rmtree(workspace_path, ignore_errors=True)

        workspace_path.parent.mkdir(parents=True, exist_ok=True)
        archive_path = await self._download_source_bundle(prepared.source_bundle_key)
        try:
            extract_source_snapshot_archive(archive_path, workspace_path)
        finally:
            archive_path.unlink(missing_ok=True)

        marker_path.parent.mkdir(parents=True, exist_ok=True)
        marker_path.write_text(expected_key, encoding="utf-8")
        return workspace_path

    async def _download_source_bundle(self, source_bundle_key: str) -> Path:
        with tempfile.NamedTemporaryFile(
            prefix="dari-pi-source-",
            suffix=".tar.gz",
            delete=False,
        ) as handle:
            archive_path = Path(handle.name)

        try:
            with archive_path.open("wb") as output:
                async for chunk in self._object_store.read_object_chunks(
                    bucket=self._source_snapshot_bucket,
                    object_key=source_bundle_key,
                ):
                    output.write(chunk)
        except Exception:
            archive_path.unlink(missing_ok=True)
            raise

        return archive_path

    async def _invoke_runner(
        self,
        payload: dict[str, object],
        *,
        runtime_environment: dict[str, str],
    ) -> dict[str, object]:
        environment = os.environ.copy()
        environment.update(runtime_environment)

        process = await asyncio.create_subprocess_exec(
            self._node_executable,
            "--import",
            "tsx",
            "runner.mjs",
            cwd=str(self._runtime_root),
            env=environment,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        request_payload = json.dumps(payload).encode("utf-8")
        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(request_payload),
                timeout=self._runner_timeout_seconds,
            )
        except TimeoutError:
            process.kill()
            await process.wait()
            raise RuntimeError("Pi runner timed out.")

        stdout_text = stdout.decode("utf-8").strip()
        stderr_text = stderr.decode("utf-8").strip()
        if not stdout_text:
            raise RuntimeError(
                "Pi runner returned no JSON payload."
                + (f" stderr: {stderr_text}" if stderr_text else "")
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
            "Pi runner failed." + (f" stderr: {stderr_text}" if stderr_text else "")
        )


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
        raise RuntimeError(f"Pi runner field {key!r} must be an object.")
    return value


def _require_string(payload: dict[str, object], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str):
        raise RuntimeError(f"Pi runner field {key!r} must be a string.")
    return value


def _require_bool(payload: dict[str, object], key: str) -> bool:
    value = payload.get(key)
    if not isinstance(value, bool):
        raise RuntimeError(f"Pi runner field {key!r} must be a boolean.")
    return value


def _require_list(payload: object) -> list[object]:
    if payload is None:
        return []
    if not isinstance(payload, list):
        raise RuntimeError("Pi runner field must be a list when present.")
    return payload
