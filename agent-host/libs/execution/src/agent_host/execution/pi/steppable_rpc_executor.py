"""Advance upstream PI steppable RPC inside a session sandbox."""

from __future__ import annotations

from agent_host.contracts import (
    PiSteppableAdvanceRequest,
    PiSteppableAdvanceResult,
    PiSteppableState,
    PreparedSessionExecution,
    SessionTurnEvent,
)

from agent_host.contracts.payload_helpers import require_dict

from ..runtime.environment import SessionRuntimeEnvironmentResolver
from ..sandboxes.sessions import SessionSandboxManager
from .snapshot_store import ObjectStorePiWorkflowSnapshotStore
from .steppable_runtime import PiSandboxRpcRuntime

_MAX_EVENT_STRING_CHARS = 64 * 1024
_MAX_EVENT_COLLECTION_ITEMS = 200
_TRUNCATION_NOTE = (
    "\n\n[Event truncated by Dari to keep the session payload below platform limits.]"
)


class PiSteppableRpcExecutor:
    """Orchestrate one PI steppable advance against a session sandbox."""

    def __init__(
        self,
        *,
        session_sandbox_manager: SessionSandboxManager,
        runtime_environment_resolver: SessionRuntimeEnvironmentResolver,
        snapshot_store: ObjectStorePiWorkflowSnapshotStore,
        timeout_seconds: int = 1800,
    ) -> None:
        self._session_sandbox_manager = session_sandbox_manager
        self._runtime_environment_resolver = runtime_environment_resolver
        self._snapshot_store = snapshot_store
        self._runtime = PiSandboxRpcRuntime(timeout_seconds=timeout_seconds)

    async def advance(
        self,
        *,
        prepared: PreparedSessionExecution,
        request: PiSteppableAdvanceRequest,
    ) -> PiSteppableAdvanceResult:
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
        await self._runtime.install(sandbox)
        await self._runtime.ensure_started(
            sandbox,
            runtime_environment=runtime_environment,
            prepared=prepared,
        )

        if request.state.snapshot_ref is not None:
            snapshot = await self._snapshot_store.read_steppable_snapshot(
                request.state.snapshot_ref
            )
            await self._runtime.request(
                sandbox,
                {"type": "restore", "snapshot": snapshot.snapshot},
            )

        response = await self._runtime.request(
            sandbox,
            {"type": "advance", "input": request.input_json},
        )
        result = require_dict(response, "data", label="PI steppable RPC field")
        state_json = require_dict(result, "state", label="PI steppable RPC field")
        snapshot_ref = await self._snapshot_store.write_steppable_snapshot(
            session_id=request.state.session_id,
            snapshot=state_json,
        )
        next_action = require_dict(result, "nextAction", label="PI steppable RPC field")
        events = tuple(_normalize_events(result.get("events")))
        return PiSteppableAdvanceResult(
            state=PiSteppableState(
                session_id=request.state.session_id,
                message_id=request.state.message_id,
                attempt=request.state.attempt,
                snapshot_ref=snapshot_ref,
            ),
            events=events,
            next_action_json=next_action,
        )


def _normalize_events(payload: object) -> list[SessionTurnEvent]:
    if not isinstance(payload, list):
        return []
    events: list[SessionTurnEvent] = []
    for item in payload:
        if isinstance(item, dict) and isinstance(item.get("type"), str):
            event_type = item["type"]
            data = dict(item)
            data.pop("type", None)
            events.append(
                SessionTurnEvent(
                    event_type=f"pi.{event_type}",
                    data=_compact_event_data(event_type, data),
                )
            )
    return events


def _compact_event_data(event_type: str, data: dict) -> dict:
    """Return a Temporal-safe event payload.

    Upstream PI events can include the full transcript (especially agent_end) or
    large tool results. The durable PI snapshot is already stored out-of-band;
    events are only persisted for the session ledger/UI, so keep the canonical
    fields and trim bulky history before the activity result crosses Temporal.
    """
    if event_type == "agent_end":
        messages = data.get("messages")
        if isinstance(messages, list):
            latest_assistant = _latest_assistant_message(messages)
            return (
                {"messages": [latest_assistant]}
                if latest_assistant
                else {"messages": []}
            )
    if event_type == "message_end":
        message = data.get("message")
        if isinstance(message, dict):
            return {"message": _compact_message(message)}
    if event_type == "tool_execution_end":
        compacted = {
            key: data.get(key)
            for key in ("toolCallId", "toolName", "isError", "result")
            if key in data
        }
        return _truncate_json_object(compacted)
    return _truncate_json_object(data)


def _latest_assistant_message(messages: list[object]) -> dict[str, object] | None:
    for message in reversed(messages):
        if isinstance(message, dict) and message.get("role") == "assistant":
            return _compact_message(message)
    return None


def _compact_message(message: dict) -> dict[str, object]:
    role = message.get("role")
    if role == "assistant":
        return _truncate_json_object(
            {
                "role": "assistant",
                "content": message.get("content")
                if isinstance(message.get("content"), list)
                else [],
            }
        )
    if role == "toolResult":
        return _truncate_json_object(
            {
                key: message.get(key)
                for key in ("role", "toolCallId", "toolName", "content", "isError")
                if key in message
            }
        )
    return _truncate_json_object(message)


def _truncate_json_object(value: dict) -> dict:
    truncated = _truncate_json_value(value)
    return truncated if isinstance(truncated, dict) else {}


def _truncate_json_value(value: object) -> object:
    if isinstance(value, str):
        return _truncate_text(value)
    if isinstance(value, list):
        truncated_items = [
            _truncate_json_value(item) for item in value[:_MAX_EVENT_COLLECTION_ITEMS]
        ]
        if len(value) > _MAX_EVENT_COLLECTION_ITEMS:
            truncated_items.append(
                {
                    "type": "text",
                    "text": f"[Truncated {len(value) - _MAX_EVENT_COLLECTION_ITEMS} additional items.]",
                }
            )
        return truncated_items
    if isinstance(value, dict):
        items = list(value.items())
        truncated = {
            str(key): _truncate_json_value(item)
            for key, item in items[:_MAX_EVENT_COLLECTION_ITEMS]
        }
        if len(items) > _MAX_EVENT_COLLECTION_ITEMS:
            truncated["_dari_truncated"] = (
                f"Truncated {len(items) - _MAX_EVENT_COLLECTION_ITEMS} additional keys."
            )
        return truncated
    return value


def _truncate_text(value: str) -> str:
    if len(value) <= _MAX_EVENT_STRING_CHARS:
        return value
    omitted = len(value) - _MAX_EVENT_STRING_CHARS
    return f"{value[:_MAX_EVENT_STRING_CHARS]}{_TRUNCATION_NOTE} [{omitted} characters omitted.]"
