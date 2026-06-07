"""Wire helpers for the custom runtime server protocol."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from .helpers.event_payloads import bound_event_data
from .runtime import (
    RuntimeAdvanceRequest,
    RuntimeStateRef,
    RuntimeTurnPrepared,
    SessionTurnEvent,
)
from .temporal import PreparedSessionExecution

_SUPPORTED_RUNTIME_ACTION_TYPES = frozenset(
    {"call_llm", "call_tool", "wait_for_user", "error"}
)


@dataclass(frozen=True, slots=True)
class CustomRuntimeAdvanceResponse:
    """Parsed response from a sandbox-local custom runtime server.

    ``state_returned`` distinguishes an omitted ``state`` field, which leaves the
    prior state unchanged, from ``"state": null``, which clears persisted state.
    """

    action_json: dict[str, object]
    events: tuple[SessionTurnEvent, ...]
    state_ref: RuntimeStateRef | None = None
    state_returned: bool = False


def build_custom_runtime_advance_payload(
    prepared: PreparedSessionExecution,
    request: RuntimeAdvanceRequest,
) -> dict[str, object]:
    turn = prepared.as_runtime_turn_prepared()
    return {
        "protocol": turn.harness_protocol,
        "session_id": turn.session_id,
        "message_id": turn.message_id,
        "attempt": turn.attempt,
        "input": request.input_json,
        "state_ref": _state_ref_to_payload(request.state.state_ref),
        "llm": turn.llm_config_json,
        "tools": _tools_payload(turn),
        "skills": [asdict(skill) for skill in turn.managed_skills],
        "runtime_metadata": turn.version_runtime_metadata_json or {},
    }


def parse_custom_runtime_advance_response(
    response: object,
) -> CustomRuntimeAdvanceResponse:
    if not isinstance(response, dict):
        raise RuntimeError("custom runtime server response must be an object.")
    state_returned = "state" in response
    state_ref = (
        _state_ref_from_response(response.get("state")) if state_returned else None
    )
    return CustomRuntimeAdvanceResponse(
        action_json=_action_from_response(response),
        events=_events_from_response(response),
        state_ref=state_ref,
        state_returned=state_returned,
    )


def _tools_payload(prepared: RuntimeTurnPrepared) -> list[dict[str, object]]:
    tools: list[dict[str, object]] = [
        {"kind": "built_in", "name": name} for name in prepared.built_in_tool_names
    ]
    tools.extend(
        {"kind": "host_custom", **asdict(tool)} for tool in prepared.host_custom_tools
    )
    tools.extend(
        {"kind": "external_custom", **asdict(tool)}
        for tool in prepared.external_custom_tools
    )
    return tools


def _state_ref_to_payload(
    state_ref: RuntimeStateRef | None,
) -> dict[str, object] | None:
    if state_ref is None:
        return None
    return {
        "bucket": state_ref.bucket,
        "object_key": state_ref.object_key,
        "schema_version": state_ref.schema_version,
        "json": state_ref.state_json,
    }


def _action_from_response(response: dict[str, object]) -> dict[str, object]:
    action = response.get("action")
    if action is None:
        return {"type": "wait_for_user"}
    if not isinstance(action, dict):
        raise RuntimeError("custom runtime server response.action must be an object.")
    parsed = dict(action)
    action_type = parsed.get("type")
    if not isinstance(action_type, str) or not action_type:
        raise RuntimeError(
            "custom runtime server response.action.type must be a non-empty string."
        )
    if action_type not in _SUPPORTED_RUNTIME_ACTION_TYPES:
        supported = ", ".join(sorted(_SUPPORTED_RUNTIME_ACTION_TYPES))
        raise RuntimeError(
            "custom runtime server response.action.type must be one of "
            f"{supported}; got {action_type!r}."
        )
    return parsed


def _events_from_response(response: dict[str, object]) -> tuple[SessionTurnEvent, ...]:
    raw_events = response.get("events", ())
    if raw_events is None:
        raw_events = ()
    if not isinstance(raw_events, list | tuple):
        raise RuntimeError("custom runtime server response.events must be a list.")
    events = list(raw_events)
    text = response.get("text")
    if text is not None:
        if not isinstance(text, str):
            raise RuntimeError("custom runtime server response.text must be a string.")
        events.insert(0, {"type": "assistant.message_completed", "text": text})
    return tuple(_event_from_response(item) for item in events)


def _state_ref_from_response(value: object) -> RuntimeStateRef:
    if value is None:
        return RuntimeStateRef()
    if not isinstance(value, dict):
        raise RuntimeError("custom runtime server response.state must be an object.")
    if not _looks_like_state_ref(value):
        return RuntimeStateRef(state_json=value)
    state_json = value.get("json")
    if state_json is not None and not isinstance(state_json, dict):
        raise RuntimeError(
            "custom runtime server response.state.json must be an object."
        )
    object_key = value.get("object_key")
    if object_key is not None and not isinstance(object_key, str):
        raise RuntimeError(
            "custom runtime server response.state.object_key must be a string."
        )
    bucket = value.get("bucket")
    if bucket is not None and not isinstance(bucket, str):
        raise RuntimeError(
            "custom runtime server response.state.bucket must be a string."
        )
    schema_version = value.get("schema_version", 1)
    if isinstance(schema_version, bool) or not isinstance(schema_version, int):
        raise RuntimeError(
            "custom runtime server response.state.schema_version must be an int."
        )
    return RuntimeStateRef(
        bucket=bucket,
        object_key=object_key,
        schema_version=schema_version,
        state_json=state_json,
    )


def _looks_like_state_ref(value: dict[str, object]) -> bool:
    return any(key in value for key in ("json", "bucket", "object_key"))


def _event_from_response(value: object) -> SessionTurnEvent:
    if not isinstance(value, dict):
        raise RuntimeError("custom runtime server event must be an object.")
    event_type = _event_type_from_response(value)
    data = _event_data_from_response(event_type, value)
    return SessionTurnEvent(event_type=event_type, data=bound_event_data(data))


def _event_data_from_response(
    event_type: str, value: dict[str, object]
) -> dict[str, object]:
    data = value.get("data")
    if data is None and event_type == "assistant.message_completed":
        text = value.get("text")
        if isinstance(text, str):
            return {"content": [{"type": "text", "text": text}]}
        content = value.get("content")
        if isinstance(content, list):
            return {"content": content}
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise RuntimeError("custom runtime server event.data must be an object.")
    return data


def _event_type_from_response(value: dict[str, object]) -> str:
    event_type = value.get("type")
    if isinstance(event_type, str) and event_type:
        return event_type
    raise RuntimeError("custom runtime server event.type must be a non-empty string.")


__all__ = [
    "CustomRuntimeAdvanceResponse",
    "build_custom_runtime_advance_payload",
    "parse_custom_runtime_advance_response",
]
