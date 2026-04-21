"""Shared source snapshot metadata normalization helpers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agent_host.domain import SourceSnapshotAuditMetadata, SourceSnapshotOrigin


@dataclass(frozen=True, slots=True)
class NormalizedSourceSnapshotMetadata:
    """Normalized metadata plus derived source snapshot fields."""

    metadata: dict[str, Any] | None
    origin: SourceSnapshotOrigin
    audit_metadata: SourceSnapshotAuditMetadata


def normalize_source_snapshot_metadata(
    metadata: dict[str, Any] | None,
) -> NormalizedSourceSnapshotMetadata:
    """Normalize CLI/API metadata into canonical audit and origin fields."""
    resolved_metadata = dict(metadata or {}) or None
    metadata_values = resolved_metadata or {}

    ci_run_id = optional_string(
        metadata_values.get("github_run_id")
    ) or optional_string(metadata_values.get("ci_run_id"))
    ci_provider = optional_string(metadata_values.get("ci_provider"))
    if ci_provider is None and ci_run_id is not None:
        ci_provider = "github_actions"

    ci_run_url = optional_string(metadata_values.get("ci_run_url"))
    raw_origin = optional_string(metadata_values.get("origin"))
    if raw_origin == SourceSnapshotOrigin.CI.value:
        origin = SourceSnapshotOrigin.CI
    elif raw_origin == SourceSnapshotOrigin.LOCAL_CLI.value:
        origin = SourceSnapshotOrigin.LOCAL_CLI
    elif any((ci_run_id, ci_provider, ci_run_url)):
        origin = SourceSnapshotOrigin.CI
    else:
        origin = SourceSnapshotOrigin.LOCAL_CLI

    return NormalizedSourceSnapshotMetadata(
        metadata=resolved_metadata,
        origin=origin,
        audit_metadata=SourceSnapshotAuditMetadata(
            git_commit_sha=optional_string(metadata_values.get("git_commit_sha"))
            or optional_string(metadata_values.get("commit_sha")),
            git_ref=optional_string(metadata_values.get("git_ref")),
            git_dirty=optional_bool(metadata_values.get("git_dirty")),
            ci_provider=ci_provider,
            ci_run_id=ci_run_id,
            ci_run_url=ci_run_url,
        ),
    )


def optional_string(value: object) -> str | None:
    """Normalize an optional string-like metadata value."""
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def optional_bool(value: object) -> bool | None:
    """Normalize an optional boolean metadata value."""
    if isinstance(value, bool):
        return value
    return None
