"""HTTP transport schemas for message resources."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from agent_host.domain import MessageStatus


class TextMessagePart(BaseModel):
    """A text message part."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["text"]
    text: str


class FileMessagePart(BaseModel):
    """A file message part."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["file"]
    file_id: str


class ImageMessagePart(BaseModel):
    """An image message part."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["image"]
    file_id: str


MessagePart = Annotated[
    TextMessagePart | FileMessagePart | ImageMessagePart,
    Field(discriminator="type"),
]


class CreateMessagePayload(BaseModel):
    """Documented async message submission payload."""

    model_config = ConfigDict(extra="forbid")

    parts: list[MessagePart] = Field(min_length=1)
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
