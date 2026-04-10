"""Transport-to-contract translation helpers for agent routes."""

from __future__ import annotations

import base64
import hashlib
from typing import Any, Protocol

from fastapi import HTTPException

from agent_host.contracts import AgentManifest, InlineSourceBundle
from agent_host.domain import SourceSnapshotAuditMetadata, SourceSnapshotOrigin


class SourceUploadPayloadLike(Protocol):
    """Minimal source-upload shape needed for route translation."""

    sha256: str
    size_bytes: int
    bundle_base64: str
    metadata: dict[str, Any] | None


def build_inline_source_bundle(source: SourceUploadPayloadLike) -> InlineSourceBundle:
    """Convert a validated HTTP source payload into a shared contract."""
    metadata = dict(source.metadata or {}) or None
    return InlineSourceBundle(
        archive_bytes=decode_inline_source_payload(source),
        archive_sha256=source.sha256.lower(),
        size_bytes=source.size_bytes,
        origin=resolve_source_origin(metadata),
        audit_metadata=build_source_snapshot_audit_metadata(metadata),
        metadata=metadata,
    )


def decode_inline_source_payload(source: SourceUploadPayloadLike) -> bytes:
    """Decode and validate the inline base64 archive payload."""
    try:
        payload = base64.b64decode(source.bundle_base64, validate=True)
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail="source.bundle_base64 must be valid base64 data",
        ) from exc

    if len(payload) != source.size_bytes:
        raise HTTPException(
            status_code=400,
            detail="source.size_bytes did not match the decoded bundle size",
        )

    digest = hashlib.sha256(payload).hexdigest()
    if digest != source.sha256.lower():
        raise HTTPException(
            status_code=400,
            detail="source.sha256 did not match the decoded bundle checksum",
        )

    return payload


def build_source_snapshot_audit_metadata(
    metadata: dict[str, Any] | None,
) -> SourceSnapshotAuditMetadata:
    """Translate raw transport metadata into typed source snapshot audit fields."""
    resolved_metadata = metadata or {}
    ci_run_id = optional_string(
        resolved_metadata.get("github_run_id")
    ) or optional_string(resolved_metadata.get("ci_run_id"))
    ci_provider = optional_string(resolved_metadata.get("ci_provider"))
    if ci_provider is None and ci_run_id is not None:
        ci_provider = "github_actions"

    return SourceSnapshotAuditMetadata(
        git_commit_sha=optional_string(resolved_metadata.get("git_commit_sha"))
        or optional_string(resolved_metadata.get("commit_sha")),
        git_ref=optional_string(resolved_metadata.get("git_ref")),
        git_dirty=optional_bool(resolved_metadata.get("git_dirty")),
        ci_provider=ci_provider,
        ci_run_id=ci_run_id,
        ci_run_url=optional_string(resolved_metadata.get("ci_run_url")),
    )


def resolve_source_origin(metadata: dict[str, Any] | None) -> SourceSnapshotOrigin:
    """Infer whether the source upload originated from local CLI or CI."""
    resolved_metadata = metadata or {}
    raw_origin = optional_string(resolved_metadata.get("origin"))
    if raw_origin == SourceSnapshotOrigin.CI.value:
        return SourceSnapshotOrigin.CI
    if raw_origin == SourceSnapshotOrigin.LOCAL_CLI.value:
        return SourceSnapshotOrigin.LOCAL_CLI
    if any(
        (
            optional_string(resolved_metadata.get("github_run_id")),
            optional_string(resolved_metadata.get("ci_run_id")),
            optional_string(resolved_metadata.get("ci_provider")),
            optional_string(resolved_metadata.get("ci_run_url")),
        )
    ):
        return SourceSnapshotOrigin.CI
    return SourceSnapshotOrigin.LOCAL_CLI


def build_agent_manifest(manifest: dict[str, Any]) -> AgentManifest:
    """Translate raw manifest transport data into the shared manifest contract."""
    try:
        return AgentManifest.from_mapping(manifest)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def resolve_agent_name(explicit_name: str | None, manifest: AgentManifest) -> str:
    """Resolve the effective agent name from the request payload."""
    manifest_name = manifest.name
    if explicit_name and manifest_name and explicit_name != manifest_name:
        raise HTTPException(
            status_code=400,
            detail="Request name did not match manifest.name",
        )
    if explicit_name:
        return explicit_name
    if manifest_name:
        return manifest_name
    raise HTTPException(status_code=400, detail="Agent name is required")


def optional_string(value: object) -> str | None:
    """Normalize an optional string-like transport value."""
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def optional_bool(value: object) -> bool | None:
    """Normalize an optional boolean transport value."""
    if isinstance(value, bool):
        return value
    return None
