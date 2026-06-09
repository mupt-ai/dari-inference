"""HTTP transport schemas for public agent routes."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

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


class AgentModelBackendBody(BaseModel):
    """Agent model backend selected for one version."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["direct", "router"]
    router_id: str | None = None

    @field_validator("router_id")
    @classmethod
    def validate_router_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("router_id must be non-empty when provided.")
        return normalized

    @model_validator(mode="after")
    def validate_backend_shape(self) -> "AgentModelBackendBody":
        if self.kind == "router" and self.router_id is None:
            raise ValueError("router_id is required when kind is 'router'.")
        if self.kind == "direct" and self.router_id is not None:
            raise ValueError("router_id is only valid when kind is 'router'.")
        return self


class AgentDirectModelBody(BaseModel):
    """Direct manifest LLM shown when the agent is not router-backed."""

    provider: str | None = None
    model: str
    llm_id: str | None = None


class AgentModelBackendPayload(BaseModel):
    """Update an agent's active model backend."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["direct", "router"]
    router_id: str | None = None

    @field_validator("router_id")
    @classmethod
    def validate_router_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("router_id must be non-empty when provided.")
        return normalized

    @model_validator(mode="after")
    def validate_backend_shape(self) -> "AgentModelBackendPayload":
        if self.kind == "router" and self.router_id is None:
            raise ValueError("router_id is required when kind is 'router'.")
        if self.kind == "direct" and self.router_id is not None:
            raise ValueError("router_id is only valid when kind is 'router'.")
        return self


class AgentModelBackendResponseBody(BaseModel):
    """Current active model backend for an agent."""

    agent_id: str
    active_version_id: str
    backend: AgentModelBackendBody
    direct_model: AgentDirectModelBody | None = None


class CreateAgentResponseBody(BaseModel):
    """Create-agent response payload."""

    id: str
    agent_id: str
    version_id: str
    agent_url: str
    active_version_id: str


class StarterAgentResponseBody(BaseModel):
    """Dashboard starter-agent response payload."""

    id: str
    agent_id: str
    version_id: str | None
    agent_url: str
    active_version_id: str | None
    publish_status: Literal["publishing", "ready", "failed"] = "ready"
    publish_failure_reason: str | None = None


class PublishAgentVersionResponseBody(BaseModel):
    """Publish-version response payload."""

    agent_id: str
    version_id: str
    agent_url: str


AgentWebhookEventType = Literal[
    "tool.call_requested",
    "session.completed",
    "session.failed",
    "batch.completed",
    "batch.failed",
    "batch.partial_failed",
]


class AgentWebhookEventTypeOption(BaseModel):
    """Human-readable metadata for one supported webhook event type."""

    value: AgentWebhookEventType
    label: str
    description: str


AGENT_WEBHOOK_DEFAULT_EVENT_TYPES: tuple[AgentWebhookEventType, ...] = (
    "tool.call_requested",
)
AGENT_WEBHOOK_EVENT_TYPE_OPTIONS: tuple[AgentWebhookEventTypeOption, ...] = (
    AgentWebhookEventTypeOption(
        value="tool.call_requested",
        label="External tool requests",
        description="Receive tool calls that your server must answer.",
    ),
    AgentWebhookEventTypeOption(
        value="session.completed",
        label="Session completed",
        description="Receive a notification when a session completes.",
    ),
    AgentWebhookEventTypeOption(
        value="session.failed",
        label="Session failed",
        description="Receive a notification when a session fails.",
    ),
    AgentWebhookEventTypeOption(
        value="batch.completed",
        label="Batch completed",
        description="Receive a notification when every session in a batch completes.",
    ),
    AgentWebhookEventTypeOption(
        value="batch.failed",
        label="Batch failed",
        description="Receive a notification when every session in a batch fails.",
    ),
    AgentWebhookEventTypeOption(
        value="batch.partial_failed",
        label="Batch partially failed",
        description="Receive a notification when a batch has mixed outcomes.",
    ),
)


class AgentWebhookConfigPayload(BaseModel):
    """Configure the agent webhook endpoint and subscribed event types."""

    model_config = ConfigDict(extra="forbid")

    webhook_url: str
    event_types: list[AgentWebhookEventType] | None = None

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

    @field_validator("event_types")
    @classmethod
    def validate_event_types(
        cls,
        value: list[AgentWebhookEventType] | None,
    ) -> list[AgentWebhookEventType] | None:
        if value is None:
            return None
        if not value:
            raise ValueError("event_types must include at least one event type.")
        deduped = list(dict.fromkeys(value))
        return deduped


class AgentWebhookConfigResponseBody(BaseModel):
    """Current agent webhook configuration."""

    webhook_url: str | None
    signing_enabled: bool
    event_types: list[AgentWebhookEventType]
    event_type_options: list[AgentWebhookEventTypeOption] = Field(
        default_factory=lambda: [
            option.model_copy() for option in AGENT_WEBHOOK_EVENT_TYPE_OPTIONS
        ]
    )
    default_event_types: list[AgentWebhookEventType] = Field(
        default_factory=lambda: list(AGENT_WEBHOOK_DEFAULT_EVENT_TYPES)
    )
    signing_secret: str | None = None


class AgentVersionSummaryResponseBody(BaseModel):
    """Published immutable version summary."""

    id: str
    agent_id: str
    source_snapshot_id: str | None
    created_at: datetime
    created_by_api_key_id: str | None = None
    is_active: bool
    source_metadata: dict[str, Any] | None = None
    archive_sha256: str | None = None
    size_bytes: int | None = None


class BundleFileTreeEntryResponseBody(BaseModel):
    """One read-only source bundle file tree entry."""

    path: str
    type: Literal["file", "directory"]
    size_bytes: int | None = None


class BundleFileTreeResponseBody(BaseModel):
    """Read-only file tree for a published version source bundle."""

    version_id: str
    files: list[BundleFileTreeEntryResponseBody]


class BundleFileContentResponseBody(BaseModel):
    """UTF-8 source bundle file content."""

    path: str
    content: str
    encoding: Literal["utf-8"] = "utf-8"
    size_bytes: int


class AgentResponseBody(BaseModel):
    """Agent summary returned by list and delete endpoints."""

    id: str
    name: str
    active_version_id: str | None
    created_at: datetime
    deleted_at: datetime | None
    publish_status: Literal["publishing", "ready", "failed"] = "ready"
    publish_failure_reason: str | None = None


class AgentsResponseBody(BaseModel):
    """List of agents owned by the caller's organization."""

    agents: list[AgentResponseBody]


class AgentSessionSummaryResponseBody(BaseModel):
    """Session summary for an agent dashboard."""

    id: str
    name: str | None = None
    message_count: int
    created_at: datetime
    last_message_created_at: datetime | None = None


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


class SessionTranscriptResponseBody(BaseModel):
    """Renderable transcript for one session."""

    agent: AgentResponseBody
    session: SessionResponseBody
    timeline: SessionTimelineBody


class AgentSessionDetailResponseBody(BaseModel):
    """Full conversation detail for one agent session."""

    agent: AgentResponseBody
    session: SessionResponseBody
    cost_summary: "SessionCostSummaryBody"
    system_prompt: str | None = None
    timeline: SessionTimelineBody


class SessionCostSummaryBody(BaseModel):
    """Aggregated session costs shown in the session detail UI."""

    token_cost_usd: Decimal
    sandbox_cost_usd: Decimal
    total_cost_usd: Decimal


class AgentVersionsResponseBody(BaseModel):
    """Versions belonging to one agent."""

    agent: AgentResponseBody
    versions: list[AgentVersionSummaryResponseBody]


class AgentVersionDetailResponseBody(BaseModel):
    """Detailed metadata for one published agent version."""

    agent: AgentResponseBody
    version: AgentVersionSummaryResponseBody
    manifest: dict[str, Any]
    source_metadata: dict[str, Any] | None = None


class AgentSessionsResponseBody(BaseModel):
    """Sessions belonging to one agent."""

    agent: AgentResponseBody
    sessions: list[AgentSessionSummaryResponseBody]
