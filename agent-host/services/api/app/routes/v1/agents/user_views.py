"""User-JWT-authed views of the agents resource.

These routes live under ``/v1/organizations/{id}/agents`` and are consumed
by the dashboard. They share response bodies and service calls with the
API-key-authed routes in ``agents/views.py``, but resolve the principal
from a verified Supabase JWT + org-membership check instead of from an
organization API key.
"""

from __future__ import annotations

import hashlib
import io
import tarfile

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    AgentAccessError,
    AgentNotFoundError,
    AgentPublishingService,
    AgentWebhookService,
    OrganizationService,
    SessionAccessError,
    SessionNotFoundError,
    SessionService,
    SourceSnapshotService,
)
from agent_host.contracts import (
    AgentResponseBody,
    AgentSessionDetailResponseBody,
    CreateAgentResponseBody,
    AgentSessionsResponseBody,
    AgentWebhookConfigPayload,
    AgentWebhookConfigResponseBody,
    AgentsResponseBody,
    CreateAgentRequest,
    CreateSourceSnapshotRequest,
)
from agent_host.domain import ArchiveFormat

from app.dependencies import (
    get_agent_publishing_service,
    get_agent_webhook_service,
    get_current_user_id,
    get_db_session,
    get_organization_service,
    get_session_service,
    get_source_snapshot_service,
)
from app.routes.v1.agents.views import (
    _build_agent_url,
    build_agent_response,
    build_webhook_config_response,
    list_agents_for_principal,
)

router = APIRouter(prefix="/organizations", tags=["agents"])

STARTER_AGENT_NAME = "hello-pi"


@router.get(
    "/{organization_id}/agents",
    response_model=AgentsResponseBody,
)
async def list_organization_agents(
    organization_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    organization_service: OrganizationService = Depends(get_organization_service),
    publishing_service: AgentPublishingService = Depends(get_agent_publishing_service),
) -> AgentsResponseBody:
    """List non-deleted agents in one organization the user belongs to."""
    await _require_organization_membership(
        session,
        organization_id=organization_id,
        user_id=user_id,
        organization_service=organization_service,
    )
    return await list_agents_for_principal(session, organization_id, publishing_service)


@router.post(
    "/{organization_id}/agents/starter",
    response_model=CreateAgentResponseBody,
    status_code=status.HTTP_201_CREATED,
)
async def ensure_starter_agent(
    request: Request,
    organization_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    organization_service: OrganizationService = Depends(get_organization_service),
    source_snapshot_service: SourceSnapshotService = Depends(
        get_source_snapshot_service
    ),
    publishing_service: AgentPublishingService = Depends(get_agent_publishing_service),
) -> CreateAgentResponseBody:
    """Publish the built-in Hello Pi starter agent for one dashboard org."""
    await _require_organization_membership(
        session,
        organization_id=organization_id,
        user_id=user_id,
        organization_service=organization_service,
    )

    existing_agents = await publishing_service.list_agents(
        session,
        principal_id=organization_id,
    )
    for agent in existing_agents:
        if agent.name == STARTER_AGENT_NAME and agent.active_version_id is not None:
            return CreateAgentResponseBody(
                id=agent.id,
                agent_id=agent.id,
                version_id=agent.active_version_id,
                active_version_id=agent.active_version_id,
                agent_url=_build_agent_url(request, agent.id),
            )

    archive_bytes = _build_hello_pi_archive_bytes()
    snapshot = await source_snapshot_service.ingest_source_snapshot(
        session,
        CreateSourceSnapshotRequest(
            archive_sha256=hashlib.sha256(archive_bytes).hexdigest(),
            size_bytes=len(archive_bytes),
            archive_format=ArchiveFormat.TAR_GZ,
            metadata={"example": STARTER_AGENT_NAME, "source": "dashboard"},
        ),
        archive_bytes=archive_bytes,
        principal_id=organization_id,
    )
    created = await publishing_service.create_agent(
        session,
        CreateAgentRequest(
            name=STARTER_AGENT_NAME,
            source_snapshot_id=snapshot.source_snapshot_id,
            runtime_metadata={"agent_host": {"starter_agent": True}},
        ),
        principal_id=organization_id,
        user_id=user_id,
    )
    return CreateAgentResponseBody(
        id=created.agent_id,
        agent_id=created.agent_id,
        version_id=created.version_id,
        agent_url=_build_agent_url(request, created.agent_id),
        active_version_id=created.active_version_id,
    )


@router.get(
    "/{organization_id}/agents/{agent_id}/sessions",
    response_model=AgentSessionsResponseBody,
)
async def list_organization_agent_sessions(
    organization_id: str,
    agent_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    organization_service: OrganizationService = Depends(get_organization_service),
    session_service: SessionService = Depends(get_session_service),
) -> AgentSessionsResponseBody:
    """List session summaries for one agent visible in the dashboard."""
    memberships = await organization_service.list_organizations(session, user_id)
    if not any(org.id == organization_id for org in memberships):
        raise HTTPException(
            status_code=403,
            detail=(
                f"User {user_id!r} cannot access organization {organization_id!r}."
            ),
        )
    try:
        return await session_service.list_agent_sessions(
            session,
            agent_id,
            principal_id=organization_id,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get(
    "/{organization_id}/agents/{agent_id}/sessions/{session_id}",
    response_model=AgentSessionDetailResponseBody,
)
async def get_organization_agent_session_detail(
    organization_id: str,
    agent_id: str,
    session_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    organization_service: OrganizationService = Depends(get_organization_service),
    session_service: SessionService = Depends(get_session_service),
) -> AgentSessionDetailResponseBody:
    """Return the full persisted conversation for one dashboard session."""
    memberships = await organization_service.list_organizations(session, user_id)
    if not any(org.id == organization_id for org in memberships):
        raise HTTPException(
            status_code=403,
            detail=(
                f"User {user_id!r} cannot access organization {organization_id!r}."
            ),
        )
    try:
        return await session_service.get_agent_session_detail(
            session,
            agent_id,
            session_id,
            principal_id=organization_id,
        )
    except (AgentNotFoundError, SessionNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (AgentAccessError, SessionAccessError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get(
    "/{organization_id}/agents/{agent_id}/webhook",
    response_model=AgentWebhookConfigResponseBody,
)
async def get_organization_agent_webhook(
    organization_id: str,
    agent_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    organization_service: OrganizationService = Depends(get_organization_service),
    webhook_service: AgentWebhookService = Depends(get_agent_webhook_service),
) -> AgentWebhookConfigResponseBody:
    """Return one dashboard agent's webhook config."""
    await _require_organization_membership(
        session,
        organization_id=organization_id,
        user_id=user_id,
        organization_service=organization_service,
    )
    try:
        config = await webhook_service.get_config(
            session,
            agent_id=agent_id,
            principal_id=organization_id,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return build_webhook_config_response(config)


@router.put(
    "/{organization_id}/agents/{agent_id}/webhook",
    response_model=AgentWebhookConfigResponseBody,
)
async def put_organization_agent_webhook(
    organization_id: str,
    agent_id: str,
    payload: AgentWebhookConfigPayload,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    organization_service: OrganizationService = Depends(get_organization_service),
    webhook_service: AgentWebhookService = Depends(get_agent_webhook_service),
) -> AgentWebhookConfigResponseBody:
    """Create or update one dashboard agent's webhook config."""
    await _require_organization_membership(
        session,
        organization_id=organization_id,
        user_id=user_id,
        organization_service=organization_service,
    )
    try:
        config = await webhook_service.upsert_config(
            session,
            agent_id=agent_id,
            principal_id=organization_id,
            webhook_url=payload.webhook_url,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return build_webhook_config_response(config)


@router.delete(
    "/{organization_id}/agents/{agent_id}/webhook",
    response_model=AgentWebhookConfigResponseBody,
)
async def delete_organization_agent_webhook(
    organization_id: str,
    agent_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    organization_service: OrganizationService = Depends(get_organization_service),
    webhook_service: AgentWebhookService = Depends(get_agent_webhook_service),
) -> AgentWebhookConfigResponseBody:
    """Clear one dashboard agent's webhook config."""
    await _require_organization_membership(
        session,
        organization_id=organization_id,
        user_id=user_id,
        organization_service=organization_service,
    )
    try:
        config = await webhook_service.delete_config(
            session,
            agent_id=agent_id,
            principal_id=organization_id,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return build_webhook_config_response(config)


@router.post(
    "/{organization_id}/agents/{agent_id}/webhook/rotate-secret",
    response_model=AgentWebhookConfigResponseBody,
)
async def rotate_organization_agent_webhook_secret(
    organization_id: str,
    agent_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    organization_service: OrganizationService = Depends(get_organization_service),
    webhook_service: AgentWebhookService = Depends(get_agent_webhook_service),
) -> AgentWebhookConfigResponseBody:
    """Rotate and return one dashboard agent's webhook signing secret."""
    await _require_organization_membership(
        session,
        organization_id=organization_id,
        user_id=user_id,
        organization_service=organization_service,
    )
    try:
        config = await webhook_service.rotate_secret(
            session,
            agent_id=agent_id,
            principal_id=organization_id,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return build_webhook_config_response(config)


@router.delete(
    "/{organization_id}/agents/{agent_id}",
    response_model=AgentResponseBody,
)
async def delete_organization_agent(
    organization_id: str,
    agent_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    organization_service: OrganizationService = Depends(get_organization_service),
    publishing_service: AgentPublishingService = Depends(get_agent_publishing_service),
) -> AgentResponseBody:
    """Soft-delete one agent, authorized by the caller's org membership."""
    memberships = await organization_service.list_organizations(session, user_id)
    if not any(org.id == organization_id for org in memberships):
        raise HTTPException(
            status_code=403,
            detail=(
                f"User {user_id!r} cannot access organization {organization_id!r}."
            ),
        )
    try:
        deleted = await publishing_service.delete_agent(
            session,
            agent_id=agent_id,
            principal_id=organization_id,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return build_agent_response(deleted)


async def _require_organization_membership(
    session: AsyncSession,
    *,
    organization_id: str,
    user_id: str,
    organization_service: OrganizationService,
) -> None:
    memberships = await organization_service.list_organizations(session, user_id)
    if not any(org.id == organization_id for org in memberships):
        raise HTTPException(
            status_code=403,
            detail=(
                f"User {user_id!r} cannot access organization {organization_id!r}."
            ),
        )


def _build_hello_pi_archive_bytes() -> bytes:
    """Return a minimal bundled source archive for the dashboard starter agent."""
    files = {
        "dari.yml": b"""name: hello-pi
harness: pi

instructions:
  system: prompts/system.md

sandbox:
  provider: e2b
  dockerfile: Dockerfile
  env:
    APP_ENV: example

llm:
  model: openai/gpt-5.5

built_in_tools:
  - read
  - bash
  - edit
  - write

custom_tools:
  - name: repo_search
    path: tools/repo_search
    kind: main
""",
        "Dockerfile": b"FROM node:20-bookworm\n\nWORKDIR /bundle\nCOPY . /bundle\n",
        "prompts/system.md": b"""You are the managed Pi example bundle.
When greeted, always begin your reply with the phrase "PI:".
Use repo_search before answering questions about checked-in files.
""",
        "tools/repo_search/tool.yml": b"""name: repo_search
description: Search the checked-out repository for matching content.
input_schema: input.schema.json
runtime: typescript
handler: handler.ts:main
retries: 2
timeout_seconds: 20
""",
        "tools/repo_search/input.schema.json": b"""{
  "type": "object",
  "properties": {
    "query": {
      "type": "string"
    }
  },
  "required": ["query"],
  "additionalProperties": false
}
""",
        "tools/repo_search/handler.ts": b"""export async function main(input: { query: string }) {
  return {
    matches: [`hello-pi matched: ${input.query}`],
  };
}
""",
    }
    buffer = io.BytesIO()
    with tarfile.open(
        fileobj=buffer, mode="w:gz", format=tarfile.PAX_FORMAT
    ) as archive:
        for relative_path, payload in files.items():
            member = tarfile.TarInfo(relative_path)
            member.size = len(payload)
            member.mode = 0o644
            member.mtime = 0
            archive.addfile(member, io.BytesIO(payload))
    return buffer.getvalue()
