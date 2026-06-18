"""Source snapshot domain types."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class SourceSnapshotStatus(StrEnum):
    """Persisted source snapshot lifecycle states."""

    PENDING_UPLOAD = "pending_upload"
    READY = "ready"
    FAILED = "failed"


class SourceSnapshotOrigin(StrEnum):
    """Origin of the publish request."""

    LOCAL_CLI = "local_cli"
    CI = "ci"


class StorageProvider(StrEnum):
    """Storage backends supported for source snapshot blobs."""

    GCS = "gcs"


class ArchiveFormat(StrEnum):
    """Archive formats accepted by the control plane."""

    TAR_GZ = "tar.gz"


DEFAULT_MAX_SOURCE_SNAPSHOT_ARCHIVE_SIZE_BYTES = 256 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class SourceSnapshotAuditMetadata:
    """Best-effort Git and CI audit fields for a snapshot."""

    git_commit_sha: str | None = None
    git_ref: str | None = None
    git_dirty: bool | None = None
    ci_provider: str | None = None
    ci_run_id: str | None = None
    ci_run_url: str | None = None


def build_source_snapshot_object_key(
    source_snapshot_id: str, archive_sha256: str
) -> str:
    """Build the immutable object key for a source snapshot blob."""
    normalized_snapshot_id = source_snapshot_id.strip()
    normalized_checksum = archive_sha256.strip().lower()
    if not normalized_snapshot_id:
        raise ValueError("source_snapshot_id must be non-empty.")
    if not normalized_checksum:
        raise ValueError("archive_sha256 must be non-empty.")

    return (
        f"source-snapshots/{normalized_snapshot_id}/sha256-{normalized_checksum}.tar.gz"
    )
