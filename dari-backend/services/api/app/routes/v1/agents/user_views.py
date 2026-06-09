"""User-JWT-authed views of the agents resource.

These routes live under ``/v1/organizations/{id}/agents`` and are consumed
by the dashboard. They share response bodies and service calls with the
API-key-authed routes in ``agents/views.py``, but resolve the principal
from a verified Supabase JWT + org-membership check instead of from an
organization API key.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.responses import StreamingResponse

from agent_host.application import (
    AgentAccessError,
    AgentNotFoundError,
    AgentPublishingService,
    ManifestValidationError,
    PreparedRuntimeBuildError,
    PreparedRuntimeBuildPlatformError,
    AgentWebhookService,
    MessageService,
    ensure_hello_pi_starter_agent,
    OrganizationAccessError,
    OrganizationNotFoundError,
    OrganizationService,
    SessionAccessError,
    SessionNotFoundError,
    SessionService,
)
from agent_host.contracts import (
    AgentModelBackendPayload,
    AgentModelBackendResponseBody,
    AgentResponseBody,
    AgentSessionDetailResponseBody,
    AgentVersionDetailResponseBody,
    AgentVersionsResponseBody,
    BundleFileContentResponseBody,
    BundleFileTreeResponseBody,
    AgentSessionsResponseBody,
    StarterAgentResponseBody,
    AgentWebhookConfigPayload,
    AgentWebhookConfigResponseBody,
    AgentsResponseBody,
)
from agent_host.domain import OrganizationRole
from app.auth import VerifiedSupabaseUser
from app.dependencies import (
    get_agent_publishing_service,
    get_agent_webhook_service,
    get_app_settings,
    get_current_user_id,
    get_db_session,
    get_db_session_factory,
    get_message_service,
    get_organization_service,
    get_session_service,
    get_temporal_client,
    get_verified_user,
)
from app.routes.v1.agents.views import (
    _build_agent_url,
    _model_backend_from_payload,
    list_agents_for_principal,
)
from app.routes.v1.sessions.views import build_session_events_stream_response
from app.settings import Settings
from app.temporal import (
    TemporalClientLike,
    TemporalNotConfiguredError,
    require_temporal_client,
    start_starter_agent_workflow,
)

router = APIRouter(prefix="/organizations", tags=["agents"])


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
    response_model=StarterAgentResponseBody,
    status_code=status.HTTP_201_CREATED,
)
async def ensure_starter_agent(
    request: Request,
    organization_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    organization_service: OrganizationService = Depends(get_organization_service),
    publishing_service: AgentPublishingService = Depends(get_agent_publishing_service),
    temporal_client: TemporalClientLike = Depends(get_temporal_client),
    settings: Settings = Depends(get_app_settings),
) -> StarterAgentResponseBody:
    """Create the built-in starter agent shell."""
    await _require_organization_membership(
        session,
        organization_id=organization_id,
        user_id=user_id,
        organization_service=organization_service,
    )
    try:
        require_temporal_client(temporal_client)
    except TemporalNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    created = await ensure_hello_pi_starter_agent(
        session,
        organization_id=organization_id,
        publishing_service=publishing_service,
    )
    if created.active_version_id is None:
        try:
            await start_starter_agent_workflow(
                temporal_client,
                settings=settings,
                agent_id=created.agent_id,
                organization_id=organization_id,
                user_id=user_id,
            )
        except TemporalNotConfiguredError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
    return StarterAgentResponseBody(
        id=created.agent_id,
        agent_id=created.agent_id,
        version_id=created.version_id,
        agent_url=_build_agent_url(request, created.agent_id),
        active_version_id=created.active_version_id,
        publish_status=created.publish_status,
        publish_failure_reason=created.publish_failure_reason,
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
    await _require_organization_membership(
        session,
        organization_id=organization_id,
        user_id=user_id,
        organization_service=organization_service,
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
    await _require_organization_membership(
        session,
        organization_id=organization_id,
        user_id=user_id,
        organization_service=organization_service,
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


@router.get("/{organization_id}/agents/{agent_id}/sessions/{session_id}/stream")
async def stream_organization_agent_session_events(
    organization_id: str,
    agent_id: str,
    session_id: str,
    request: Request,
    replay_once: bool = False,
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_db_session_factory),
    verified_user: VerifiedSupabaseUser = Depends(get_verified_user),
    organization_service: OrganizationService = Depends(get_organization_service),
    session_service: SessionService = Depends(get_session_service),
    message_service: MessageService = Depends(get_message_service),
) -> StreamingResponse:
    """Stream persisted events for one dashboard session over SSE."""
    async with session_factory() as session:
        try:
            user_id = await organization_service.require_approved_user_id(
                session,
                supabase_user_id=verified_user.subject,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

        await _require_organization_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
            organization_service=organization_service,
        )
        try:
            await session_service.get_agent_session_detail(
                session,
                agent_id,
                session_id,
                principal_id=organization_id,
            )
        except (AgentNotFoundError, SessionNotFoundError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (AgentAccessError, SessionAccessError) as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    return await build_session_events_stream_response(
        session_id=session_id,
        request=request,
        principal_id=organization_id,
        session_factory=session_factory,
        message_service=message_service,
        replay_once=replay_once,
    )


@router.get(
    "/{organization_id}/agents/{agent_id}/versions",
    response_model=AgentVersionsResponseBody,
)
async def list_organization_agent_versions(
    organization_id: str,
    agent_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    organization_service: OrganizationService = Depends(get_organization_service),
    publishing_service: AgentPublishingService = Depends(get_agent_publishing_service),
) -> AgentVersionsResponseBody:
    """List published versions for one dashboard agent."""
    await _require_organization_membership(
        session,
        organization_id=organization_id,
        user_id=user_id,
        organization_service=organization_service,
    )
    try:
        return await publishing_service.list_agent_versions(
            session,
            agent_id=agent_id,
            principal_id=organization_id,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get(
    "/{organization_id}/agents/{agent_id}/versions/{version_id}",
    response_model=AgentVersionDetailResponseBody,
)
async def get_organization_agent_version(
    organization_id: str,
    agent_id: str,
    version_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    organization_service: OrganizationService = Depends(get_organization_service),
    publishing_service: AgentPublishingService = Depends(get_agent_publishing_service),
) -> AgentVersionDetailResponseBody:
    """Return dashboard metadata for one published agent version."""
    await _require_organization_membership(
        session,
        organization_id=organization_id,
        user_id=user_id,
        organization_service=organization_service,
    )
    try:
        return await publishing_service.get_agent_version(
            session,
            agent_id=agent_id,
            version_id=version_id,
            principal_id=organization_id,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get(
    "/{organization_id}/agents/{agent_id}/model-backend",
    response_model=AgentModelBackendResponseBody,
)
async def get_organization_agent_model_backend(
    organization_id: str,
    agent_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    organization_service: OrganizationService = Depends(get_organization_service),
    publishing_service: AgentPublishingService = Depends(get_agent_publishing_service),
) -> AgentModelBackendResponseBody:
    """Return the active model backend for one dashboard agent."""
    await _require_organization_admin(
        session,
        organization_id=organization_id,
        user_id=user_id,
        organization_service=organization_service,
    )
    try:
        return await publishing_service.get_agent_model_backend(
            session,
            agent_id=agent_id,
            principal_id=organization_id,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ManifestValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put(
    "/{organization_id}/agents/{agent_id}/model-backend",
    response_model=AgentModelBackendResponseBody,
)
async def put_organization_agent_model_backend(
    organization_id: str,
    agent_id: str,
    payload: AgentModelBackendPayload,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    organization_service: OrganizationService = Depends(get_organization_service),
    publishing_service: AgentPublishingService = Depends(get_agent_publishing_service),
) -> AgentModelBackendResponseBody:
    """Publish a new active version with an updated model backend."""
    await _require_organization_admin(
        session,
        organization_id=organization_id,
        user_id=user_id,
        organization_service=organization_service,
    )
    try:
        return await publishing_service.update_agent_model_backend(
            session,
            agent_id=agent_id,
            principal_id=organization_id,
            backend=_model_backend_from_payload(payload),
            user_id=user_id,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ManifestValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except PreparedRuntimeBuildError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except PreparedRuntimeBuildPlatformError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get(
    "/{organization_id}/agents/{agent_id}/versions/{version_id}/bundle",
    response_model=BundleFileTreeResponseBody,
)
async def list_organization_agent_version_bundle_files(
    organization_id: str,
    agent_id: str,
    version_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    organization_service: OrganizationService = Depends(get_organization_service),
    publishing_service: AgentPublishingService = Depends(get_agent_publishing_service),
) -> BundleFileTreeResponseBody:
    """List dashboard-visible files in a version's uploaded source bundle."""
    await _require_organization_membership(
        session,
        organization_id=organization_id,
        user_id=user_id,
        organization_service=organization_service,
    )
    try:
        return await publishing_service.list_agent_version_bundle_files(
            session,
            agent_id=agent_id,
            version_id=version_id,
            principal_id=organization_id,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get(
    "/{organization_id}/agents/{agent_id}/versions/{version_id}/bundle/file",
    response_model=BundleFileContentResponseBody,
)
async def get_organization_agent_version_bundle_file(
    organization_id: str,
    agent_id: str,
    version_id: str,
    path: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    organization_service: OrganizationService = Depends(get_organization_service),
    publishing_service: AgentPublishingService = Depends(get_agent_publishing_service),
) -> BundleFileContentResponseBody:
    """Return one UTF-8 file from a dashboard version source bundle."""
    await _require_organization_membership(
        session,
        organization_id=organization_id,
        user_id=user_id,
        organization_service=organization_service,
    )
    try:
        return await publishing_service.get_agent_version_bundle_file(
            session,
            agent_id=agent_id,
            version_id=version_id,
            path=path,
            principal_id=organization_id,
        )
    except (AgentNotFoundError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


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
    return AgentWebhookConfigResponseBody.model_validate(config, from_attributes=True)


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
            event_types=payload.event_types,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return AgentWebhookConfigResponseBody.model_validate(config, from_attributes=True)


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
    return AgentWebhookConfigResponseBody.model_validate(config, from_attributes=True)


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
    return AgentWebhookConfigResponseBody.model_validate(config, from_attributes=True)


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
    await _require_organization_membership(
        session,
        organization_id=organization_id,
        user_id=user_id,
        organization_service=organization_service,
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
    return AgentResponseBody.model_validate(deleted, from_attributes=True)


async def _require_organization_membership(
    session: AsyncSession,
    *,
    organization_id: str,
    user_id: str,
    organization_service: OrganizationService,
) -> None:
    await _require_organization_membership_record(
        session,
        organization_id=organization_id,
        user_id=user_id,
        organization_service=organization_service,
    )


async def _require_organization_admin(
    session: AsyncSession,
    *,
    organization_id: str,
    user_id: str,
    organization_service: OrganizationService,
) -> None:
    membership = await _require_organization_membership_record(
        session,
        organization_id=organization_id,
        user_id=user_id,
        organization_service=organization_service,
    )
    if membership.role not in {OrganizationRole.OWNER, OrganizationRole.ADMIN}:
        raise HTTPException(
            status_code=403,
            detail=f"User {user_id!r} cannot manage model backends for organization {organization_id!r}.",
        )


async def _require_organization_membership_record(
    session: AsyncSession,
    *,
    organization_id: str,
    user_id: str,
    organization_service: OrganizationService,
):
    try:
        return await organization_service.require_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OrganizationAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
