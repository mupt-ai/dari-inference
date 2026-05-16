"""Shared source snapshot metadata normalization helpers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agent_host.contracts.helpers.diagnostic_fields import (
    coerce_optional_bool,
    coerce_optional_string,
)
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

    ci_run_id = coerce_optional_string(
        metadata_values.get("github_run_id"), strip=True
    ) or coerce_optional_string(metadata_values.get("ci_run_id"), strip=True)
    ci_provider = coerce_optional_string(metadata_values.get("ci_provider"), strip=True)
    if ci_provider is None and ci_run_id is not None:
        ci_provider = "github_actions"

    ci_run_url = coerce_optional_string(metadata_values.get("ci_run_url"), strip=True)
    raw_origin = coerce_optional_string(metadata_values.get("origin"), strip=True)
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
            git_commit_sha=coerce_optional_string(
                metadata_values.get("git_commit_sha"), strip=True
            )
            or coerce_optional_string(metadata_values.get("commit_sha"), strip=True),
            git_ref=coerce_optional_string(metadata_values.get("git_ref"), strip=True),
            git_dirty=coerce_optional_bool(metadata_values.get("git_dirty")),
            ci_provider=ci_provider,
            ci_run_id=ci_run_id,
            ci_run_url=ci_run_url,
        ),
    )
