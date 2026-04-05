"""Public agent routes."""

from __future__ import annotations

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
    PublishInlineAgentVersionRequest,
)
from app.constants import PUBLIC_API_PREFIX
from app.dependencies import (
    get_inline_agent_publishing_service,
    get_principal_id,
)
from app.routes.v1.agents.translation import (
    build_inline_source_bundle,
    resolve_agent_name,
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
                name=resolve_agent_name(payload.name, payload.manifest),
                manifest=payload.manifest,
                source=build_inline_source_bundle(payload.source),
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
                source=build_inline_source_bundle(payload.source),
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


def _build_agent_url(request: Request, agent_id: str) -> str:
    return f"{str(request.base_url).rstrip('/')}{PUBLIC_API_PREFIX}/agents/{agent_id}"
