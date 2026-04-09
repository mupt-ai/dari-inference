"""HTTP transport schemas for session resources."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict

from agent_host.domain import MessageStatus, SessionStatus


class SessionResponseBody(BaseModel):
    """Documented session response payload."""

    model_config = ConfigDict(extra="forbid")

    id: str
    agent_id: str
    version_id: str
    status: SessionStatus
    last_message_id: str | None = None
    last_message_status: MessageStatus | None = None
    created_at: datetime
