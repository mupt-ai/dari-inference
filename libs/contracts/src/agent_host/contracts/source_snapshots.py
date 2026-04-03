"""Contracts for source snapshot upload flows."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from agent_host.domain import (
    ArchiveFormat,
    SourceSnapshotAuditMetadata,
    SourceSnapshotOrigin,
    SourceSnapshotStatus,
)


@dataclass(frozen=True, slots=True)
class CreateSourceSnapshotRequest:
    """Request to reserve an immutable source snapshot upload."""

    archive_sha256: str
    size_bytes: int
    archive_format: ArchiveFormat = ArchiveFormat.TAR_GZ
    origin: SourceSnapshotOrigin = SourceSnapshotOrigin.LOCAL_CLI
    audit_metadata: SourceSnapshotAuditMetadata = field(
        default_factory=SourceSnapshotAuditMetadata
    )
    metadata: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class CreateSourceSnapshotResponse:
    """Response returned after reserving an upload target."""

    source_snapshot_id: str
    bucket: str
    object_key: str
    upload_url: str
    upload_headers: dict[str, str]
    expires_at: datetime
    status: SourceSnapshotStatus


@dataclass(frozen=True, slots=True)
class FinalizeSourceSnapshotResponse:
    """Response returned after verifying an uploaded snapshot."""

    source_snapshot_id: str
    status: SourceSnapshotStatus
    failure_reason: str | None = None
