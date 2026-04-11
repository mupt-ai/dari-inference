"""HTTP transport schemas for public agent routes."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class CreateAgentPayload(BaseModel):
    """Create-agent request payload."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    manifest: dict[str, Any]
    source_snapshot_id: str = Field(min_length=1)
    runtime_metadata: dict[str, Any] | None = None
    execution_backend_id: str | None = Field(default=None, min_length=1)


class PublishAgentVersionPayload(BaseModel):
    """Publish-version request payload."""

    model_config = ConfigDict(extra="forbid")

    manifest: dict[str, Any] | None = None
    source_snapshot_id: str = Field(min_length=1)
    runtime_metadata: dict[str, Any] | None = None
    execution_backend_id: str | None = Field(default=None, min_length=1)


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
