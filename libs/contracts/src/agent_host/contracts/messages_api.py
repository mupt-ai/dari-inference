"""HTTP transport schemas for message resources."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from agent_host.domain import MessageStatus


class CreateMessagePayload(BaseModel):
    """Documented async message submission payload."""

    model_config = ConfigDict(extra="forbid")

    parts: list[dict[str, Any]] = Field(min_length=1)
    metadata: dict[str, Any] | None = None


class MessageResponseBody(BaseModel):
    """Documented message response payload."""

    model_config = ConfigDict(extra="forbid")

    id: str
    session_id: str
    sequence_number: int
    parts: list[dict[str, Any]]
    metadata: dict[str, Any] | None = None
    status: MessageStatus
    attempt: int
    output: dict[str, Any] | None = None
    created_at: datetime
    completed_at: datetime | None = None
