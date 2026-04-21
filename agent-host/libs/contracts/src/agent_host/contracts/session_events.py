"""Contracts for durable session events."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass(frozen=True, slots=True)
class UserMessageEventRequest:
    """Canonical request to append one user message event."""

    content: list[dict[str, Any]]
    metadata: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class SessionEventRecord:
    """Canonical persisted session event."""

    event_id: str
    session_id: str
    message_id: str | None
    sequence_number: int
    event_type: str
    data: dict[str, Any]
    created_at: datetime
