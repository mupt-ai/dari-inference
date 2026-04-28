"""HTTP transport schemas for public agent routes."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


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


class AgentSessionsResponseBody(BaseModel):
    """Sessions belonging to one agent."""

    agent: AgentResponseBody
    sessions: list[AgentSessionSummaryResponseBody]
