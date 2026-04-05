"""Public agent routes."""

from __future__ import annotations

import base64
import hashlib
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from agent_host.application import (
    AgentAccessError,
    AgentNotFoundError,
    InlineAgentPublishingService,
    SourceSnapshotFinalizeError,
)
from agent_host.contracts import (
    CreateInlineAgentRequest,
    InlineSourceBundle,
    PublishInlineAgentVersionRequest,
)
from agent_host.domain import SourceSnapshotAuditMetadata, SourceSnapshotOrigin
from app.constants import PUBLIC_API_PREFIX
from app.dependencies import (
    get_inline_agent_publishing_service,
    get_principal_id,
)

router = APIRouter(prefix="/agents", tags=["agents"])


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


@router.post(
    "",
    response_model=CreateAgentResponseBody,
    status_code=status.HTTP_201_CREATED,
)
async def create_agent(
    request: Request,
    payload: CreateAgentPayload,
    principal_id: str = Depends(get_principal_id),
    inline_publishing_service: InlineAgentPublishingService = Depends(
        get_inline_agent_publishing_service
    ),
) -> CreateAgentResponseBody:
    """Create an agent and its initial active version."""
    try:
        created = await inline_publishing_service.create_agent(
            CreateInlineAgentRequest(
                name=_resolve_agent_name(payload.name, payload.manifest),
                manifest=payload.manifest,
                source=_build_inline_source_bundle(payload.source),
                runtime_metadata=payload.runtime_metadata,
            ),
            principal_id=principal_id,
        )
    except SourceSnapshotFinalizeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return CreateAgentResponseBody(
        id=created.agent_id,
        agent_id=created.agent_id,
        version_id=created.version_id,
        agent_url=_build_agent_url(request, created.agent_id),
        active_version_id=created.active_version_id,
    )


@router.post(
    "/{agent_id}/versions",
    response_model=PublishAgentVersionResponseBody,
    status_code=status.HTTP_201_CREATED,
)
async def publish_agent_version(
    request: Request,
    agent_id: str,
    payload: PublishAgentVersionPayload,
    principal_id: str = Depends(get_principal_id),
    inline_publishing_service: InlineAgentPublishingService = Depends(
        get_inline_agent_publishing_service
    ),
) -> PublishAgentVersionResponseBody:
    """Publish a new immutable version for an existing agent."""
    try:
        published = await inline_publishing_service.publish_agent_version(
            PublishInlineAgentVersionRequest(
                agent_id=agent_id,
                source=_build_inline_source_bundle(payload.source),
                manifest=payload.manifest,
                runtime_metadata=payload.runtime_metadata,
            ),
            principal_id=principal_id,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except SourceSnapshotFinalizeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return PublishAgentVersionResponseBody(
        agent_id=published.agent_id,
        version_id=published.version_id,
        agent_url=_build_agent_url(request, published.agent_id),
    )


def _build_inline_source_bundle(source: SourceUploadPayload) -> InlineSourceBundle:
    metadata = dict(source.metadata or {}) or None
    return InlineSourceBundle(
        archive_bytes=_decode_inline_source_payload(source),
        archive_sha256=source.sha256.lower(),
        size_bytes=source.size_bytes,
        origin=_resolve_source_origin(metadata),
        audit_metadata=_build_source_snapshot_audit_metadata(metadata),
        metadata=metadata,
    )


def _decode_inline_source_payload(source: SourceUploadPayload) -> bytes:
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


def _build_agent_url(request: Request, agent_id: str) -> str:
    return f"{str(request.base_url).rstrip('/')}{PUBLIC_API_PREFIX}/agents/{agent_id}"


def _build_source_snapshot_audit_metadata(
    metadata: dict[str, Any] | None,
) -> SourceSnapshotAuditMetadata:
    resolved_metadata = metadata or {}
    ci_run_id = _optional_string(
        resolved_metadata.get("github_run_id")
    ) or _optional_string(resolved_metadata.get("ci_run_id"))
    ci_provider = _optional_string(resolved_metadata.get("ci_provider"))
    if ci_provider is None and ci_run_id is not None:
        ci_provider = "github_actions"

    return SourceSnapshotAuditMetadata(
        git_commit_sha=_optional_string(resolved_metadata.get("git_commit_sha"))
        or _optional_string(resolved_metadata.get("commit_sha")),
        git_ref=_optional_string(resolved_metadata.get("git_ref")),
        git_dirty=_optional_bool(resolved_metadata.get("git_dirty")),
        ci_provider=ci_provider,
        ci_run_id=ci_run_id,
        ci_run_url=_optional_string(resolved_metadata.get("ci_run_url")),
    )


def _resolve_source_origin(
    metadata: dict[str, Any] | None,
) -> SourceSnapshotOrigin:
    resolved_metadata = metadata or {}
    raw_origin = _optional_string(resolved_metadata.get("origin"))
    if raw_origin == SourceSnapshotOrigin.CI.value:
        return SourceSnapshotOrigin.CI
    if raw_origin == SourceSnapshotOrigin.LOCAL_CLI.value:
        return SourceSnapshotOrigin.LOCAL_CLI
    if any(
        (
            _optional_string(resolved_metadata.get("github_run_id")),
            _optional_string(resolved_metadata.get("ci_run_id")),
            _optional_string(resolved_metadata.get("ci_provider")),
            _optional_string(resolved_metadata.get("ci_run_url")),
        )
    ):
        return SourceSnapshotOrigin.CI
    return SourceSnapshotOrigin.LOCAL_CLI


def _optional_string(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def _optional_bool(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    return None


def _resolve_agent_name(explicit_name: str | None, manifest: dict[str, Any]) -> str:
    manifest_name = manifest.get("name")
    if explicit_name and manifest_name and explicit_name != manifest_name:
        raise HTTPException(
            status_code=400,
            detail="Request name did not match manifest.name",
        )
    if explicit_name:
        return explicit_name
    if isinstance(manifest_name, str) and manifest_name.strip():
        return manifest_name.strip()
    raise HTTPException(status_code=400, detail="Agent name is required")
