"""Run native PI stepped execution inside the session sandbox."""

from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import PurePosixPath
from typing import Any

from agent_host.contracts import (
    PiPreparedCompactionRequest,
    PiPreparedProviderRequest,
    PiToolExecutionRequest,
    PiWorkflowKernelInitializeRequest,
    PiWorkflowKernelInitializeResult,
    PiWorkflowKernelState,
    PiWorkflowKernelStepRequest,
    PiWorkflowKernelStepResult,
    PreparedSessionExecution,
    SessionTurnEvent,
    SessionTurnResult,
)

from ..runtime.environment import SessionRuntimeEnvironmentResolver
from ..sandboxes.sessions import SessionSandboxManager
from .sandbox_kernel_runner import PI_SANDBOX_KERNEL_RUNNER
from .snapshot_store import (
    ObjectStorePiWorkflowSnapshotStore,
    PiWorkflowSnapshotBundle,
)

_RUNNER_PATH = PurePosixPath(".dari") / "agent-resources" / "pi-kernel-runner.cjs"


class PiSandboxKernelExecutor:
    """Execute PI initialize/step operations in the session sandbox."""

    def __init__(
        self,
        *,
        session_sandbox_manager: SessionSandboxManager,
        runtime_environment_resolver: SessionRuntimeEnvironmentResolver,
        snapshot_store: ObjectStorePiWorkflowSnapshotStore,
        timeout_seconds: int = 1800,
        pi_sdk_import: str | None = None,
    ) -> None:
        self._session_sandbox_manager = session_sandbox_manager
        self._runtime_environment_resolver = runtime_environment_resolver
        self._snapshot_store = snapshot_store
        self._timeout_seconds = timeout_seconds
        self._pi_sdk_import = pi_sdk_import

    async def initialize(
        self,
        *,
        prepared: PreparedSessionExecution,
        request: PiWorkflowKernelInitializeRequest,
    ) -> PiWorkflowKernelInitializeResult:
        existing = None
        if request.snapshot_ref is not None:
            existing = await self._snapshot_store.read_snapshot(request.snapshot_ref)
        payload = await self._run_sandbox_operation(
            prepared=prepared,
            operation="initialize",
            input_payload={
                "request": _compact_dataclass(request),
                "snapshot": None if existing is None else existing.to_json_dict(),
            },
        )
        snapshot = PiWorkflowSnapshotBundle.from_json_dict(payload["snapshot"])
        snapshot_ref = await self._snapshot_store.write_snapshot(
            session_id=request.session_id,
            bundle=snapshot,
        )
        return PiWorkflowKernelInitializeResult(
            state=PiWorkflowKernelState(
                session_id=request.session_id,
                message_id=request.message_id,
                attempt=request.attempt,
                snapshot_ref=snapshot_ref,
            ),
            next_command_json=_require_dict(
                payload["initialized"], "next_command_json"
            ),
        )

    async def step(
        self,
        *,
        prepared: PreparedSessionExecution,
        request: PiWorkflowKernelStepRequest,
    ) -> PiWorkflowKernelStepResult:
        snapshot = await self._snapshot_store.read_snapshot(request.state.snapshot_ref)
        payload = await self._run_sandbox_operation(
            prepared=prepared,
            operation="step",
            input_payload={
                "command": request.command_json,
                "snapshot": snapshot.to_json_dict(),
            },
        )
        raw_result = _require_dict(payload, "result")
        next_snapshot = PiWorkflowSnapshotBundle.from_json_dict(payload["snapshot"])
        snapshot_ref = await self._snapshot_store.write_snapshot(
            session_id=request.state.session_id,
            bundle=next_snapshot,
        )
        tool_requests = _build_tool_requests(raw_result.get("toolExecutionRequests"))
        return PiWorkflowKernelStepResult(
            state=PiWorkflowKernelState(
                session_id=request.state.session_id,
                message_id=request.state.message_id,
                attempt=request.state.attempt,
                snapshot_ref=snapshot_ref,
            ),
            next_action=_require_string(raw_result, "nextAction"),
            events=tuple(_build_boundary_events(raw_result, tool_requests)),
            tool_execution_requests=tuple(tool_requests),
            prepared_provider_request=_build_prepared_request(
                raw_result.get("providerRequest")
                or raw_result.get("preparedProviderRequest")
            ),
            prepared_compaction_request=_build_compaction_request(
                raw_result.get("preparedCompactionRequest")
            ),
            terminal_turn_result=_build_terminal_turn_result(
                raw_result,
                next_snapshot.last_terminal_messages,
            ),
        )

    async def _run_sandbox_operation(
        self,
        *,
        prepared: PreparedSessionExecution,
        operation: str,
        input_payload: dict[str, Any],
    ) -> dict[str, Any]:
        runtime_environment = (
            await self._runtime_environment_resolver.build_sandbox_environment(
                prepared.session_id
            )
        )
        acquisition = (
            await self._session_sandbox_manager.acquire_for_prepared_execution(
                prepared,
                runtime_environment=runtime_environment,
            )
        )
        sandbox = acquisition.sandbox
        runner_path = _sandbox_path(sandbox.workspace_root, _RUNNER_PATH)
        await sandbox.write_file(runner_path, PI_SANDBOX_KERNEL_RUNNER)
        envs = dict(runtime_environment)
        envs["DARI_SANDBOX_WORKSPACE_ROOT"] = sandbox.workspace_root
        if self._pi_sdk_import:
            envs["DARI_PI_SDK_IMPORT"] = self._pi_sdk_import
        command = await sandbox.run_command(
            command=("node", runner_path),
            envs=envs,
            timeout_seconds=self._timeout_seconds,
            stdin_text=json.dumps({"operation": operation, **input_payload}),
        )
        if command.exit_code != 0:
            raise RuntimeError(
                "Sandbox PI kernel runner failed "
                f"with exit code {command.exit_code}: {command.stderr or command.stdout}"
            )
        try:
            decoded = json.loads(command.stdout or "{}")
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                f"Sandbox PI kernel runner returned invalid JSON: {command.stdout!r}"
            ) from exc
        if not isinstance(decoded, dict):
            raise RuntimeError("Sandbox PI kernel runner response must be an object.")
        return decoded


def _build_tool_requests(payload: object) -> list[PiToolExecutionRequest]:
    if payload is None:
        return []
    if not isinstance(payload, list):
        raise RuntimeError("PI toolExecutionRequests must be an array.")
    requests: list[PiToolExecutionRequest] = []
    for item in payload:
        if not isinstance(item, dict):
            raise RuntimeError("PI toolExecutionRequests entries must be objects.")
        requests.append(
            PiToolExecutionRequest(
                tool_call_id=_require_string(item, "toolCallId"),
                tool_name=_require_string(item, "toolName"),
                raw_arguments=item.get("rawArguments"),
                args=item.get("args"),
            )
        )
    return requests


def _build_prepared_request(payload: object) -> PiPreparedProviderRequest | None:
    if payload is None:
        return None
    data = _require_mapping(payload, "prepared request")
    return PiPreparedProviderRequest(
        model_json=_build_provider_model(_require_dict(data, "model")),
        context_json=_require_dict(data, "context"),
        options_json=_require_dict(data, "options"),
    )


def _build_compaction_request(payload: object) -> PiPreparedCompactionRequest | None:
    prepared = _build_prepared_request(payload)
    if prepared is None:
        return None
    return PiPreparedCompactionRequest(
        model_json=prepared.model_json,
        context_json=prepared.context_json,
        options_json=prepared.options_json,
    )


def _build_provider_model(model: dict[str, Any]) -> dict[str, Any]:
    return {
        key: model[key]
        for key in ("id", "api", "baseUrl", "reasoning", "headers")
        if key in model
    }


def _build_boundary_events(
    result: dict[str, Any],
    tool_requests: list[PiToolExecutionRequest],
) -> list[SessionTurnEvent]:
    events = [
        SessionTurnEvent(
            event_type="tool.call.prepared",
            data={
                "tool_call_id": request.tool_call_id,
                "tool_name": request.tool_name,
                "raw_arguments": request.raw_arguments,
                "args": request.args,
            },
        )
        for request in tool_requests
    ]
    for event in result.get("coreEvents") or []:
        events.extend(_normalize_core_event(event))
    for event in result.get("sessionEvents") or []:
        events.extend(_normalize_session_event(event))
    return events


def _normalize_core_event(payload: object) -> list[SessionTurnEvent]:
    if not isinstance(payload, dict) or not isinstance(payload.get("type"), str):
        return []
    event_type = payload["type"]
    if event_type == "turn_start":
        return [SessionTurnEvent(event_type="assistant.turn.start", data={})]
    if event_type == "turn_end":
        return [
            SessionTurnEvent(
                event_type="assistant.turn.end",
                data={
                    "message": payload.get("message"),
                    "tool_results": payload.get("toolResults"),
                },
            )
        ]
    if event_type == "message_start":
        return [
            SessionTurnEvent(
                event_type=_message_lifecycle_event_type(
                    payload.get("message"), "start"
                ),
                data={"message": payload.get("message")},
            )
        ]
    if event_type == "message_end":
        return [
            SessionTurnEvent(
                event_type=_message_lifecycle_event_type(payload.get("message"), "end"),
                data={"message": payload.get("message")},
            )
        ]
    if event_type == "message_update":
        assistant_event = payload.get("assistantMessageEvent")
        if (
            isinstance(assistant_event, dict)
            and assistant_event.get("type") == "text_delta"
        ):
            return [
                SessionTurnEvent(
                    event_type="message.output.delta",
                    data={"type": "text_delta", "text": assistant_event.get("delta")},
                )
            ]
        if (
            isinstance(assistant_event, dict)
            and assistant_event.get("type") == "thinking_delta"
        ):
            return [
                SessionTurnEvent(
                    event_type="assistant.thinking.delta",
                    data={
                        "type": "thinking_delta",
                        "text": assistant_event.get("delta"),
                    },
                )
            ]
        return [
            SessionTurnEvent(
                event_type="assistant.message.update",
                data={
                    "message": payload.get("message"),
                    "assistant_message_event": assistant_event,
                },
            )
        ]
    if event_type == "tool_execution_start":
        return [
            SessionTurnEvent(
                event_type="tool.execution.start",
                data={
                    "tool_call_id": payload.get("toolCallId"),
                    "tool_name": payload.get("toolName"),
                    "args": payload.get("args"),
                },
            )
        ]
    if event_type == "tool_execution_update":
        return [
            SessionTurnEvent(
                event_type="tool.execution.update",
                data={
                    "tool_call_id": payload.get("toolCallId"),
                    "tool_name": payload.get("toolName"),
                    "args": payload.get("args"),
                    "partial_result": payload.get("partialResult"),
                },
            )
        ]
    if event_type == "tool_execution_end":
        return [
            SessionTurnEvent(
                event_type="tool.execution.end",
                data={
                    "tool_call_id": payload.get("toolCallId"),
                    "tool_name": payload.get("toolName"),
                    "result": payload.get("result"),
                    "is_error": payload.get("isError"),
                },
            )
        ]
    return [SessionTurnEvent(event_type=f"pi.core.{event_type}", data={"raw": payload})]


def _normalize_session_event(payload: object) -> list[SessionTurnEvent]:
    if not isinstance(payload, dict) or not isinstance(payload.get("type"), str):
        return []
    event_type = payload["type"]
    mapped = {
        "queue_update": "session.queue.updated",
        "compaction_start": "session.compaction.start",
        "compaction_end": "session.compaction.end",
        "auto_retry_start": "session.auto_retry.start",
        "auto_retry_end": "session.auto_retry.end",
    }.get(event_type, f"pi.session.{event_type}")
    data = dict(payload)
    data.pop("type", None)
    return [SessionTurnEvent(event_type=mapped, data=data)]


def _build_terminal_turn_result(
    result: dict[str, Any],
    terminal_messages: tuple[Any, ...] | None,
) -> SessionTurnResult | None:
    state = _require_dict(result, "state")
    terminal_status = state.get("terminalStatus")
    if terminal_status not in {"completed", "failed"}:
        terminal_status = result.get("nextAction")
    if terminal_status not in {"completed", "failed"}:
        return None
    messages = list(terminal_messages or result.get("terminalMessages") or [])
    parts = _extract_turn_output_parts(messages)
    if terminal_status == "completed":
        return SessionTurnResult(
            status="completed",
            output={"parts": parts},
            events=tuple(
                SessionTurnEvent(
                    event_type="message.output.delta",
                    data={"type": "text_delta", "text": part["text"]},
                )
                for part in parts
                if part.get("type") == "text"
            ),
        )
    error = {"message": _extract_error_message(messages)}
    output: dict[str, Any] = {"error": error}
    if parts:
        output["parts"] = parts
    return SessionTurnResult(status="failed", output=output, events=())


def _extract_turn_output_parts(messages: list[Any]) -> list[dict[str, Any]]:
    parts: list[dict[str, Any]] = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        if message.get("role") == "assistant" and isinstance(
            message.get("content"), list
        ):
            for item in message["content"]:
                if not isinstance(item, dict):
                    continue
                if item.get("type") == "text" and isinstance(item.get("text"), str):
                    parts.append({"type": "text", "text": item["text"]})
                if item.get("type") == "toolCall" and isinstance(item.get("id"), str):
                    parts.append(
                        {
                            "type": "tool_call",
                            "id": item["id"],
                            "name": item.get("name"),
                            "arguments": item.get("arguments") or {},
                        }
                    )
        if message.get("role") == "toolResult":
            parts.append(
                {
                    "type": "tool_result",
                    "tool_call_id": message.get("toolCallId"),
                    "tool_name": message.get("toolName"),
                    "content": message.get("content"),
                    "is_error": bool(message.get("isError")),
                }
            )
    return parts


def _extract_error_message(messages: list[Any]) -> str:
    for message in reversed(messages):
        if isinstance(message, dict) and message.get("role") == "assistant":
            if isinstance(message.get("errorMessage"), str):
                return message["errorMessage"]
            if isinstance(message.get("error"), str):
                return message["error"]
    return "PI turn failed."


def _message_lifecycle_event_type(message: object, phase: str) -> str:
    role = message.get("role") if isinstance(message, dict) else None
    return {
        "assistant": f"assistant.message.{phase}",
        "toolResult": f"tool.result.{phase}",
        "custom": f"custom.message.{phase}",
        "user": f"user.message.{phase}",
    }.get(role, f"message.{phase}")


def _compact_dataclass(value: object) -> dict[str, Any]:
    return _strip_none(asdict(value))


def _strip_none(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _strip_none(item) for key, item in value.items() if item is not None
        }
    if isinstance(value, (list, tuple)):
        return [_strip_none(item) for item in value]
    return value


def _sandbox_path(root: str, relative: PurePosixPath) -> str:
    return str(PurePosixPath(root).joinpath(relative))


def _require_dict(payload: dict[str, Any], key: str) -> dict[str, Any]:
    value = payload.get(key)
    if not isinstance(value, dict):
        raise RuntimeError(f"PI runner response field {key!r} must be an object.")
    return value


def _require_mapping(payload: object, label: str) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise RuntimeError(f"PI {label} must be an object.")
    return payload


def _require_string(payload: dict[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value:
        raise RuntimeError(f"PI runner response field {key!r} must be a string.")
    return value
