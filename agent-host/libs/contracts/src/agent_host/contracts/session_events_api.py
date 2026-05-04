"""HTTP transport schemas for session event routes."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .messages_api import MessagePart


class UserMessageEventPayload(BaseModel):
    """One user message submitted through the session event API."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["user.message"]
    content: list[MessagePart] = Field(min_length=1)
    metadata: dict[str, Any] | None = None


class ToolResultEventPayload(BaseModel):
    """One caller-executed tool result submitted through the session event API."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["tool.result"]
    message_id: str
    tool_call_id: str
    result: Any = None
    is_error: bool = False


SessionEventPayload = Annotated[
    UserMessageEventPayload | ToolResultEventPayload,
    Field(discriminator="type"),
]


class SendSessionEventsPayload(BaseModel):
    """Append one or more events to a session."""

    model_config = ConfigDict(extra="forbid")

    events: list[SessionEventPayload] = Field(min_length=1)


class SessionEventResponseBody(BaseModel):
    """One persisted session event."""

    model_config = ConfigDict(extra="forbid")

    id: str
    session_id: str
    message_id: str | None = None
    type: str
    data: dict[str, Any]
    created_at: datetime


class SessionEventsResponseBody(BaseModel):
    """List of persisted session events."""

    model_config = ConfigDict(extra="forbid")

    events: list[SessionEventResponseBody]
