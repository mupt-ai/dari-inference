"""HTTP transport schemas for public agent routes."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .sessions_api import SessionResponseBody


class CreateAgentPayload(BaseModel):
    """Create-agent request payload."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    source_snapshot_id: str = Field(min_length=1)
    runtime_metadata: dict[str, Any] | None = None


class PublishAgentVersionPayload(BaseModel):
    """Publish-version request payload."""

    model_config = ConfigDict(extra="forbid")

    source_snapshot_id: str = Field(min_length=1)
    runtime_metadata: dict[str, Any] | None = None


class CreateAgentResponseBody(BaseModel):
    """Create-agent response payload."""

    id: str
    agent_id: str
    version_id: str
    agent_url: str
    active_version_id: str


class PublishAgentVersionResponseBody(BaseModel):
    """Publish-version response payload."""

    agent_id: str
    version_id: str
    agent_url: str


class AgentWebhookConfigPayload(BaseModel):
    """Configure the agent webhook endpoint for external tool requests."""

    model_config = ConfigDict(extra="forbid")

    webhook_url: str

    @field_validator("webhook_url")
    @classmethod
    def validate_webhook_url(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("webhook_url must be non-empty.")
        parsed = urlsplit(normalized)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("webhook_url must be an absolute http(s) URL.")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("webhook_url must not contain userinfo.")
        try:
            parsed.port
        except ValueError as exc:
            raise ValueError("webhook_url contains an invalid port.") from exc
        return normalized


class AgentWebhookConfigResponseBody(BaseModel):
    """Current agent webhook configuration."""

    webhook_url: str | None
    signing_enabled: bool
    signing_secret: str | None = None


class AgentResponseBody(BaseModel):
    """Agent summary returned by list and delete endpoints."""

    id: str
    name: str
    active_version_id: str | None
    created_at: datetime
    deleted_at: datetime | None


class AgentsResponseBody(BaseModel):
    """List of agents owned by the caller's organization."""

    agents: list[AgentResponseBody]


class AgentSessionSummaryResponseBody(BaseModel):
    """Session summary for an agent dashboard."""

    id: str
    message_count: int


class TimelineUserMessageItemBody(BaseModel):
    """Renderable user message timeline item."""

    type: Literal["user_message"] = "user_message"
    id: str
    message_id: str
    content: list[Any]
    created_at: datetime


class TimelineAssistantMessageItemBody(BaseModel):
    """Renderable assistant message timeline item."""

    type: Literal["assistant_message"] = "assistant_message"
    id: str
    message_id: str
    status: Literal["queued", "running", "waiting_for_tool", "completed", "failed"]
    content: list[Any]
    created_at: datetime
    error_message: str | None = None


class TimelineToolCallItemBody(BaseModel):
    """Renderable tool call timeline item."""

    type: Literal["tool_call"] = "tool_call"
    id: str
    message_id: str
    tool_call_id: str
    tool_name: str
    arguments: Any = Field(default_factory=dict)
    status: Literal["requested", "running", "completed", "failed"] = "requested"
    result: Any = None
    is_error: bool = False
    created_at: datetime
    completed_at: datetime | None = None


SessionTimelineItemBody = Annotated[
    TimelineUserMessageItemBody
    | TimelineAssistantMessageItemBody
    | TimelineToolCallItemBody,
    Field(discriminator="type"),
]


class SessionTimelineBody(BaseModel):
    """Renderable timeline derived from the canonical session ledger."""

    items: list[SessionTimelineItemBody]


class AgentSessionDetailResponseBody(BaseModel):
    """Full conversation detail for one agent session."""

    agent: AgentResponseBody
    session: SessionResponseBody
    system_prompt: str | None = None
    timeline: SessionTimelineBody


class AgentSessionsResponseBody(BaseModel):
    """Sessions belonging to one agent."""

    agent: AgentResponseBody
    sessions: list[AgentSessionSummaryResponseBody]
