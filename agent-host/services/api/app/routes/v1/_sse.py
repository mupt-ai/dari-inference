"""Shared SSE streaming helpers for public v1 routes."""

from __future__ import annotations

import json

STREAM_POLL_INTERVAL_SECONDS = 0.25


def _parse_last_event_id(last_event_id: str | None) -> int:
    if not last_event_id or not last_event_id.startswith("evt_"):
        return 0
    try:
        return int(last_event_id.removeprefix("evt_"))
    except ValueError:
        return 0


def _format_sse_event(
    *, event_id: str, event_type: str, data: dict[str, object]
) -> str:
    payload = json.dumps(data, separators=(",", ":"))
    return f"id: {event_id}\nevent: {event_type}\ndata: {payload}\n\n"
