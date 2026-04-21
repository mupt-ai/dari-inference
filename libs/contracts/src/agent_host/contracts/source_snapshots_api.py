"""HTTP transport schemas for public source snapshot routes."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class CreateSourceSnapshotPayload(BaseModel):
    """Reserve-upload request payload."""

    model_config = ConfigDict(extra="forbid")

    format: Literal["tar.gz"]
    sha256: str = Field(min_length=1)
    size_bytes: int = Field(gt=0)
    metadata: dict[str, Any] | None = None


class CreateSourceSnapshotResponseBody(BaseModel):
    """Reserved upload target plus snapshot identity."""

    source_snapshot_id: str
    upload_url: str
    upload_headers: dict[str, str]
    expires_at: str
    status: str


class FinalizeSourceSnapshotResponseBody(BaseModel):
    """Finalize response payload."""

    source_snapshot_id: str
    status: str
    failure_reason: str | None = None


class SourceSnapshotManifestResponseBody(BaseModel):
    """Parsed manifest + resolved system prompt for an uploaded snapshot."""

    source_snapshot_id: str
    manifest: dict[str, Any]
    system_prompt: str
