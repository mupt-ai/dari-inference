"""Contracts for durable session messages."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from agent_host.domain import MessageStatus


@dataclass(frozen=True, slots=True)
class MessageResponse:
    """Canonical message resource returned from the application layer."""

    id: str
    session_id: str
    sequence_number: int
    parts: list[dict[str, object]]
    metadata: dict[str, object] | None
    status: MessageStatus
    attempt: int
    output: dict[str, object] | None
    created_at: datetime
    completed_at: datetime | None


@dataclass(frozen=True, slots=True)
class MessageEventRecord:
    """Canonical persisted event emitted for one durable message."""

    event_id: str
    message_id: str
    session_id: str
    sequence_number: int
    event_type: str
    data: dict[str, object]
    created_at: datetime
