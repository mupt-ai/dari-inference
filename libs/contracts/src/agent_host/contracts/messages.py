"""Contracts for durable message resources."""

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
    status: MessageStatus
    output: dict[str, Any] | None
    attempt: int
    created_at: datetime
    completed_at: datetime | None
