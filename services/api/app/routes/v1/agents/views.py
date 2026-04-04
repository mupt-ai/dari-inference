"""Public agent routes."""

from __future__ import annotations

import base64
import hashlib
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    AgentAccessError,
    AgentNotFoundError,
    AgentPublishingService,
    SourceSnapshotService,
)
from agent_host.contracts import (
    CreateAgentRequest,
    CreateSourceSnapshotRequest,
    PublishAgentVersionRequest,
)
from agent_host.domain import ArchiveFormat, SourceSnapshotAuditMetadata
from app.dependencies import (
    get_agent_publishing_service,
    get_db_session,
    get_principal_id,
    get_source_snapshot_service,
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
    payload: CreateAgentPayload,
    principal_id: str = Depends(get_principal_id),
    session: AsyncSession = Depends(get_db_session),
    source_snapshot_service: SourceSnapshotService = Depends(
        get_source_snapshot_service
    ),
    publishing_service: AgentPublishingService = Depends(
        get_agent_publishing_service
    ),
) -> CreateAgentResponseBody:
    """Create an agent and its initial active version."""
    agent_name = _resolve_agent_name(payload.name, payload.manifest)
    source_snapshot_id = await _create_ready_source_snapshot(
        payload.source,
        principal_id=principal_id,
        session=session,
        service=source_snapshot_service,
    )

    created = await publishing_service.create_agent(
        session,
        CreateAgentRequest(
            name=agent_name,
            source_snapshot_id=source_snapshot_id,
            manifest=payload.manifest,
            runtime_metadata=payload.runtime_metadata,
        ),
        principal_id=principal_id,
    )
    return CreateAgentResponseBody(
        id=created.agent_id,
        agent_id=created.agent_id,
        version_id=created.version_id,
        agent_url=created.agent_url,
        active_version_id=created.active_version_id,
    )


@router.post(
    "/{agent_id}/versions",
    response_model=PublishAgentVersionResponseBody,
    status_code=status.HTTP_201_CREATED,
)
async def publish_agent_version(
    agent_id: str,
    payload: PublishAgentVersionPayload,
    principal_id: str = Depends(get_principal_id),
    session: AsyncSession = Depends(get_db_session),
    source_snapshot_service: SourceSnapshotService = Depends(
        get_source_snapshot_service
    ),
    publishing_service: AgentPublishingService = Depends(
        get_agent_publishing_service
    ),
) -> PublishAgentVersionResponseBody:
    """Publish a new immutable version for an existing agent."""
    source_snapshot_id = await _create_ready_source_snapshot(
        payload.source,
        principal_id=principal_id,
        session=session,
        service=source_snapshot_service,
    )

    try:
        published = await publishing_service.publish_agent_version(
            session,
            PublishAgentVersionRequest(
                agent_id=agent_id,
                source_snapshot_id=source_snapshot_id,
                manifest=payload.manifest,
                runtime_metadata=payload.runtime_metadata,
            ),
            principal_id=principal_id,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    return PublishAgentVersionResponseBody(
        agent_id=published.agent_id,
        version_id=published.version_id,
        agent_url=published.agent_url,
    )


async def _create_ready_source_snapshot(
    source: SourceUploadPayload,
    *,
    principal_id: str,
    session: AsyncSession,
    service: SourceSnapshotService,
) -> str:
    payload = _decode_inline_source_payload(source)
    finalized = await service.ingest_source_snapshot(
        session,
        _build_create_source_snapshot_request(source),
        archive_bytes=payload,
        principal_id=principal_id,
    )
    if finalized.status != "ready":
        detail = finalized.failure_reason or (
            "Source snapshot failed verification after upload."
        )
        raise HTTPException(status_code=400, detail=detail)
    return finalized.source_snapshot_id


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


def _build_create_source_snapshot_request(
    source: SourceUploadPayload,
) -> CreateSourceSnapshotRequest:
    metadata = dict(source.metadata or {})
    ci_run_id = _optional_string(metadata.get("github_run_id")) or _optional_string(
        metadata.get("ci_run_id")
    )
    ci_provider = _optional_string(metadata.get("ci_provider"))
    if ci_provider is None and ci_run_id is not None:
        ci_provider = "github_actions"

    return CreateSourceSnapshotRequest(
        archive_sha256=source.sha256.lower(),
        size_bytes=source.size_bytes,
        archive_format=ArchiveFormat.TAR_GZ,
        audit_metadata=SourceSnapshotAuditMetadata(
            git_commit_sha=_optional_string(metadata.get("commit_sha")),
            git_ref=_optional_string(metadata.get("git_ref")),
            git_dirty=_optional_bool(metadata.get("git_dirty")),
            ci_provider=ci_provider,
            ci_run_id=ci_run_id,
            ci_run_url=_optional_string(metadata.get("ci_run_url")),
        ),
        metadata=metadata or None,
    )
def _resolve_agent_name(
    explicit_name: str | None, manifest: dict[str, Any]
) -> str:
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


def _optional_string(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def _optional_bool(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    return None
