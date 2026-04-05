"""HTTP translation helpers for message responses."""

from __future__ import annotations

from datetime import UTC, datetime

from agent_host.contracts import MessageResponse, MessageResponseBody


def build_message_response(record: MessageResponse) -> MessageResponseBody:
    """Convert the canonical message contract into the API response shape."""
    return MessageResponseBody(
        id=record.id,
        session_id=record.session_id,
        status=record.status,
        output=record.output,
        attempt=record.attempt,
        created_at=_normalize_datetime(record.created_at),
        completed_at=_normalize_datetime(record.completed_at),
    )


def _normalize_datetime(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value
