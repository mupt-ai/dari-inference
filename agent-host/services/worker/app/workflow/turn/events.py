"""Session turn event builders used by workflow action handlers."""

from __future__ import annotations

from agent_host.contracts import SessionTurnEvent


def external_tool_validation_failed_event(
    *,
    tool_call_id: str,
    tool_name: str,
    error_message: str,
    arguments: object,
) -> SessionTurnEvent:
    """Return the event emitted when caller-executed tool input is invalid."""
    return SessionTurnEvent(
        event_type="tool.call_failed",
        data={
            "tool_call_id": tool_call_id,
            "tool_name": tool_name,
            "reason": "input_schema_validation_failed",
            "error": error_message,
            "arguments": arguments,
        },
    )


def external_tool_requested_event(
    *,
    tool_call_id: str,
    tool_name: str,
    arguments: object,
    input_schema: dict,
    output_schema: dict | None,
    expires_at: str,
    attempt: int,
) -> SessionTurnEvent:
    """Return the event emitted when waiting on a caller-executed tool."""
    return SessionTurnEvent(
        event_type="tool.call_requested",
        data={
            "tool_call_id": tool_call_id,
            "tool_name": tool_name,
            "arguments": arguments,
            "input_schema": input_schema,
            "output_schema": output_schema,
            "expires_at": expires_at,
            "attempt": attempt,
        },
    )


def external_tool_timeout_event(
    *,
    tool_call_id: str,
    tool_name: str,
    error_message: str,
) -> SessionTurnEvent:
    """Return the event emitted when a caller-executed tool times out."""
    return SessionTurnEvent(
        event_type="tool.call_failed",
        data={
            "tool_call_id": tool_call_id,
            "tool_name": tool_name,
            "error": error_message,
            "is_error": True,
            "reason": "timeout",
        },
    )


def managed_tool_activity_failed_event(
    *,
    tool_call_id: str,
    tool_name: str,
    error_message: str,
    activity: object,
) -> SessionTurnEvent:
    """Return the event emitted when a host-managed tool activity times out."""
    return SessionTurnEvent(
        event_type="tool.call_failed",
        data={
            "tool_call_id": tool_call_id,
            "tool_name": tool_name,
            "error": error_message,
            "is_error": True,
            "reason": "activity_timeout",
            "activity": activity,
        },
    )


def managed_tool_requested_event(
    *,
    tool_call_id: str,
    tool_name: str,
    arguments: object,
    attempt: int,
) -> SessionTurnEvent:
    """Return the event emitted before a host-managed tool runs."""
    return SessionTurnEvent(
        event_type="tool.call_requested",
        data={
            "tool_call_id": tool_call_id,
            "tool_name": tool_name,
            "arguments": arguments,
            "attempt": attempt,
        },
    )
