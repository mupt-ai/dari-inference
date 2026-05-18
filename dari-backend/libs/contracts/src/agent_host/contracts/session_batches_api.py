"""HTTP transport schemas for session batches."""

from __future__ import annotations

from typing import Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from agent_host.domain import SessionBatchStatus

from .messages_api import MessagePart
from .session_metadata import validate_session_metadata
from .sessions_api import CreateSessionPayload

_BATCH_IDEMPOTENCY_KEY_MAX_LENGTH = 128
_BATCH_MAX_ITEMS = 100


class CreateSessionBatchMessagePayload(BaseModel):
    """Initial user message to send to a batch-created session."""

    model_config = ConfigDict(extra="forbid")

    content: list[MessagePart] = Field(min_length=1)
    metadata: dict[str, object] | None = None


class CreateSessionBatchItemPayload(BaseModel):
    """One session creation request inside a batch."""

    model_config = ConfigDict(extra="forbid")

    agent_id: str
    version_id: str | None = None
    llm_id: str | None = None
    metadata: dict[str, str] | None = None
    secrets: dict[str, str] | None = None
    message: CreateSessionBatchMessagePayload

    @field_validator("agent_id")
    @classmethod
    def validate_agent_id(cls, value: str) -> str:
        if not isinstance(value, str) or value.strip() == "":
            raise ValueError("Batch item agent_id must be a non-empty string.")
        return value.strip()

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value: dict[str, str] | None) -> dict[str, str]:
        """Validate optional caller-defined session metadata."""
        return validate_session_metadata(value)


class CreateSessionBatchPayload(BaseModel):
    """Create several sessions and enqueue one initial message for each."""

    model_config = ConfigDict(extra="forbid")

    idempotency_key: str | None = None
    items: list[CreateSessionBatchItemPayload] = Field(
        min_length=1,
        max_length=_BATCH_MAX_ITEMS,
    )

    @field_validator("idempotency_key")
    @classmethod
    def validate_idempotency_key(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if normalized == "":
            raise ValueError("Batch idempotency_key must be non-empty when provided.")
        if len(normalized) > _BATCH_IDEMPOTENCY_KEY_MAX_LENGTH:
            raise ValueError(
                "Batch idempotency_key may be at most "
                f"{_BATCH_IDEMPOTENCY_KEY_MAX_LENGTH} characters."
            )
        return normalized

    @model_validator(mode="after")
    def validate_single_agent(self) -> Self:
        agent_ids = {item.agent_id for item in self.items}
        if len(agent_ids) > 1:
            raise ValueError("Session batch items must all use the same agent_id.")
        return self


class SessionBatchSessionBody(BaseModel):
    """One session entry in a batch response."""

    model_config = ConfigDict(extra="forbid")

    index: int
    session_id: str | None = None
    status: SessionBatchStatus
    last_message_status: str | None = None
    agent_id: str
    version_id: str | None = None
    llm_id: str | None = None
    metadata: dict[str, str] = Field(default_factory=dict)
    transcript_url: str | None = None
    error: str | None = None


class SessionBatchCountsBody(BaseModel):
    """Aggregated child-session status counts."""

    model_config = ConfigDict(extra="forbid")

    queued: int = 0
    running: int = 0
    completed: int = 0
    failed: int = 0


class CreateSessionBatchResponseBody(BaseModel):
    """Response returned after batch creation."""

    model_config = ConfigDict(extra="forbid")

    batch_id: str
    status: SessionBatchStatus
    sessions: list[SessionBatchSessionBody]


class SessionBatchResponseBody(BaseModel):
    """Current status of a session batch."""

    model_config = ConfigDict(extra="forbid")

    batch_id: str
    status: SessionBatchStatus
    counts: SessionBatchCountsBody
    sessions: list[SessionBatchSessionBody]


# Convenience model for code paths that need session creation semantics per item.
def item_session_payload(item: CreateSessionBatchItemPayload) -> CreateSessionPayload:
    return CreateSessionPayload(
        version_id=item.version_id,
        secrets=item.secrets,
        llm_id=item.llm_id,
        metadata=item.metadata,
    )
