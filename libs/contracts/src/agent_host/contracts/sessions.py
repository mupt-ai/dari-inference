"""Contracts for session resources."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from agent_host.domain import MessageStatus, SessionStatus


@dataclass(frozen=True, slots=True)
class SessionResponse:
    """Canonical session resource returned from the application layer."""

    id: str
    agent_id: str
    version_id: str
    storage_binding_id: str | None
    status: SessionStatus
    last_message_id: str | None
    last_message_status: MessageStatus | None
    created_at: datetime
