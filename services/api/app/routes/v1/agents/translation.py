"""Transport-to-contract translation helpers for agent routes."""

from __future__ import annotations

import base64
import hashlib
from typing import Any, Protocol

from fastapi import HTTPException

from agent_host.application.source_snapshot_metadata import (
    normalize_source_snapshot_metadata,
)
from agent_host.contracts import AgentManifest, InlineSourceBundle


class SourceUploadPayloadLike(Protocol):
    """Minimal source-upload shape needed for route translation."""

    sha256: str
    size_bytes: int
    bundle_base64: str
    metadata: dict[str, Any] | None


def build_inline_source_bundle(source: SourceUploadPayloadLike) -> InlineSourceBundle:
    """Convert a validated HTTP source payload into a shared contract."""
    normalized_metadata = normalize_source_snapshot_metadata(source.metadata)
    return InlineSourceBundle(
        archive_bytes=decode_inline_source_payload(source),
        archive_sha256=source.sha256.lower(),
        size_bytes=source.size_bytes,
        origin=normalized_metadata.origin,
        audit_metadata=normalized_metadata.audit_metadata,
        metadata=normalized_metadata.metadata,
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
