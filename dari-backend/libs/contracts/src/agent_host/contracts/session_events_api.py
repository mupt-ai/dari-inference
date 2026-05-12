"""HTTP transport schemas for session event routes."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .messages_api import MessagePart
from .sessions_api import CreateSessionPayload, SessionResponseBody


class UserMessageEventPayload(BaseModel):
    """One user message submitted through the session event API."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["user.message"]
    content: list[MessagePart] = Field(min_length=1)
    metadata: dict[str, Any] | None = None


class ToolResultSubmittedEventPayload(BaseModel):
    """One caller-executed tool result submitted through the session event API."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["tool.result_submitted"]
    message_id: str
    tool_call_id: str
    result: Any = None
    is_error: bool = False


SessionEventPayload = Annotated[
    UserMessageEventPayload | ToolResultSubmittedEventPayload,
    Field(discriminator="type"),
]


SendSessionEventsPayload = SessionEventPayload


class SendAgentMessagePayload(BaseModel):
    """Create a session for an agent and submit its first user message."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["user.message"]
    content: list[MessagePart] = Field(min_length=1)
    metadata: dict[str, Any] | None = None
    session: CreateSessionPayload | None = None


class SessionEventActorBody(BaseModel):
    """Actor metadata for one public session ledger event."""

    model_config = ConfigDict(extra="forbid")

    type: str
    id: str | None = None


class SessionEventResponseBody(BaseModel):
    """One persisted canonical session ledger event."""

    model_config = ConfigDict(extra="forbid")

    id: str
    session_id: str
    sequence_number: int
    message_id: str | None = None
    type: str
    source: str
    actor: SessionEventActorBody
    data: dict[str, Any]
    created_at: datetime


class SessionEventPostMessageSummaryBody(BaseModel):
    """Message summary returned after event ingress."""

    model_config = ConfigDict(extra="forbid")

    id: str
    status: str


class SendSessionEventResponseBody(BaseModel):
    """Response for one event ingress request."""

    model_config = ConfigDict(extra="forbid")

    event: SessionEventResponseBody
    message: SessionEventPostMessageSummaryBody | None = None
    session: SessionResponseBody


class SessionEventsResponseBody(BaseModel):
    """List of persisted session ledger events."""

    model_config = ConfigDict(extra="forbid")

    events: list[SessionEventResponseBody]


# Backwards-compatible Python export name only; the public event type is renamed.
ToolResultEventPayload = ToolResultSubmittedEventPayload
