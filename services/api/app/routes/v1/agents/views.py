"""Public agent routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    AgentAccessError,
    AgentNotFoundError,
    AgentPublishingService,
    SourceSnapshotAccessError,
    SourceSnapshotNotFoundError,
    SourceSnapshotNotReadyError,
)
from agent_host.contracts import (
    CreateAgentRequest,
    PublishAgentVersionRequest,
)
from app.constants import PUBLIC_API_PREFIX
from app.dependencies import (
    get_agent_publishing_service,
    get_db_session,
    get_principal_id,
)

router = APIRouter(prefix="/agents", tags=["agents"])


class CreateAgentPayload(BaseModel):
    """Create-agent request payload."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    manifest: dict[str, Any]
    source_snapshot_id: str = Field(min_length=1)
    runtime_metadata: dict[str, Any] | None = None


class PublishAgentVersionPayload(BaseModel):
    """Publish-version request payload."""

    model_config = ConfigDict(extra="forbid")

    manifest: dict[str, Any] | None = None
    source_snapshot_id: str = Field(min_length=1)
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
    session: AsyncSession = Depends(get_db_session),
    principal_id: str = Depends(get_principal_id),
    publishing_service: AgentPublishingService = Depends(get_agent_publishing_service),
) -> CreateAgentResponseBody:
    """Create an agent and its initial active version."""
    try:
        created = await publishing_service.create_agent(
            session,
            CreateAgentRequest(
                name=_resolve_agent_name(payload.name, payload.manifest),
                manifest=payload.manifest,
                source_snapshot_id=payload.source_snapshot_id,
                runtime_metadata=payload.runtime_metadata,
            ),
            principal_id=principal_id,
        )
    except SourceSnapshotNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SourceSnapshotAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except SourceSnapshotNotReadyError as exc:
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
    session: AsyncSession = Depends(get_db_session),
    principal_id: str = Depends(get_principal_id),
    publishing_service: AgentPublishingService = Depends(get_agent_publishing_service),
) -> PublishAgentVersionResponseBody:
    """Publish a new immutable version for an existing agent."""
    try:
        published = await publishing_service.publish_agent_version(
            session,
            PublishAgentVersionRequest(
                agent_id=agent_id,
                source_snapshot_id=payload.source_snapshot_id,
                manifest=payload.manifest,
                runtime_metadata=payload.runtime_metadata,
            ),
            principal_id=principal_id,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except SourceSnapshotNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SourceSnapshotAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except SourceSnapshotNotReadyError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return PublishAgentVersionResponseBody(
        agent_id=published.agent_id,
        version_id=published.version_id,
        agent_url=_build_agent_url(request, published.agent_id),
    )


def _build_agent_url(request: Request, agent_id: str) -> str:
    return f"{str(request.base_url).rstrip('/')}{PUBLIC_API_PREFIX}/agents/{agent_id}"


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
