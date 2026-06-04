"""Telemetry helpers for sandbox-backed tool execution."""

from __future__ import annotations

import time

from agent_host.contracts import RuntimeToolCallRequest
from agent_host.observability import capture as capture_event

_BUILTIN_TOOL_NAMES = frozenset({"read", "write", "edit", "bash", "grep", "find", "ls"})


def emit_tool_call_event(
    *,
    request: RuntimeToolCallRequest,
    session_id: str | None,
    organization_id: str | None,
    user_id: str | None,
    started_at: float,
    status: str,
    error_type: str | None,
) -> None:
    if session_id is None:
        return
    properties: dict[str, object] = {
        "tool_name": request.tool_name,
        "is_builtin": request.tool_name in _BUILTIN_TOOL_NAMES,
        "duration_ms": int((time.monotonic() - started_at) * 1000),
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
