"""Contracts for durable session messages."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from agent_host.domain import MessageStatus


@dataclass(frozen=True, slots=True)
class MessageResponse:
    """Canonical message resource returned from the application layer."""

    id: str
    session_id: str
    sequence_number: int
    parts: list[dict[str, Any]]
    metadata: dict[str, Any] | None
    status: MessageStatus
    attempt: int
    output: dict[str, Any] | None
    created_at: datetime
    completed_at: datetime | None
