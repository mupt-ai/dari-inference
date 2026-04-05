"""HTTP transport schemas for public agent routes."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class SourceUploadPayload(BaseModel):
    """Inline upload payload posted by the CLI."""

    type: Literal["upload"]
    format: Literal["tar.gz"]
    sha256: str
    size_bytes: int = Field(gt=0)
    file_count: int = Field(gt=0)
    bundle_base64: str
    metadata: dict[str, Any] | None = None


class CreateAgentPayload(BaseModel):
    """Create-agent request payload."""

    name: str | None = None
    manifest: dict[str, Any]
    source: SourceUploadPayload
    runtime_metadata: dict[str, Any] | None = None


class PublishAgentVersionPayload(BaseModel):
    """Publish-version request payload."""

    manifest: dict[str, Any] | None = None
    source: SourceUploadPayload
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
