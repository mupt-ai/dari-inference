"""Public agent routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    AgentAccessError,
    AgentNameAmbiguousError,
    AgentNotFoundError,
    AgentPublishingService,
    AgentWebhookService,
    MessageService,
    ManifestValidationError,
    PreparedRuntimeBuildError,
    PreparedRuntimeBuildPlatformError,
    SourceSnapshotAccessError,
    SourceSnapshotNotFoundError,
    SourceSnapshotNotReadyError,
    SessionService,
    StorageBindingAccessError,
    StorageBindingNotFoundError,
    StorageBindingValidationError,
    VersionNotFoundError,
)
from agent_host.contracts import (
    AgentModelBackendPayload,
    AgentModelBackendResponseBody,
    AgentResponseBody,
    AgentsResponseBody,
    AgentSessionsResponseBody,
    AgentVersionDetailResponseBody,
    AgentVersionsResponseBody,
    BundleFileContentResponseBody,
    BundleFileTreeResponseBody,
    AgentWebhookConfigPayload,
    AgentWebhookConfigResponseBody,
    CreateAgentPayload,
    CreateAgentRequest,
    CreateAgentResponseBody,
    CreateSessionPayload,
    PublishAgentVersionPayload,
    SendAgentMessagePayload,
    SendSessionEventResponseBody,
    PublishAgentVersionRequest,
    PublishAgentVersionResponseBody,
    SessionResponseBody,
    UserMessageEventPayload,
    direct_model_backend,
    router_model_backend,
)
from app.constants import PUBLIC_API_PREFIX
from app.dependencies import (
    get_agent_publishing_service,
    get_agent_webhook_service,
    get_api_key_id,
    get_app_settings,
    get_api_key_user_id,
    get_db_session,
    get_message_service,
    get_principal_id,
    get_session_service,
    get_temporal_client,
)
from app.routes.v1.sessions.views import append_session_event_and_wake_workflow
from app.settings import Settings
from app.temporal import (
    TemporalClientLike,
    TemporalNotConfiguredError,
    require_temporal_client,
)

router = APIRouter(prefix="/agents", tags=["agents"])


async def list_agents_for_principal(
    session: AsyncSession,
    principal_id: str,
    publishing_service: AgentPublishingService,
) -> AgentsResponseBody:
    """Return the list-agents response body for an already-resolved principal.

    The route handler resolves `principal_id` from whichever auth context it
    accepts (org API key, user JWT + org membership, etc.) and then delegates
    the fetch + shaping to this helper so every entry point returns the same
    shape.
    """
    summaries = await publishing_service.list_agents(
        session,
        principal_id=principal_id,
    )
    return AgentsResponseBody(
        agents=[
            AgentResponseBody.model_validate(summary, from_attributes=True)
            for summary in summaries
        ]
    )


@router.get("", response_model=AgentsResponseBody)
async def list_agents(
    session: AsyncSession = Depends(get_db_session),
    principal_id: str = Depends(get_principal_id),
    publishing_service: AgentPublishingService = Depends(get_agent_publishing_service),
) -> AgentsResponseBody:
    """List non-deleted agents owned by the caller's organization."""
    return await list_agents_for_principal(session, principal_id, publishing_service)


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
    api_key_id: str = Depends(get_api_key_id),
    user_id: str = Depends(get_api_key_user_id),
    publishing_service: AgentPublishingService = Depends(get_agent_publishing_service),
) -> CreateAgentResponseBody:
    """Create an agent and its initial active version."""
    try:
        created = await publishing_service.create_agent(
            session,
            CreateAgentRequest(
                name=payload.name,
                source_snapshot_id=payload.source_snapshot_id,
                runtime_metadata=payload.runtime_metadata,
            ),
            principal_id=principal_id,
            api_key_id=api_key_id,
            user_id=user_id,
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
    except PreparedRuntimeBuildError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except PreparedRuntimeBuildPlatformError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ManifestValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AgentNameAmbiguousError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "ambiguous_agent_name",
                "message": str(exc),
                "agents": exc.agents,
            },
        ) from exc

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
    api_key_id: str = Depends(get_api_key_id),
    user_id: str = Depends(get_api_key_user_id),
    publishing_service: AgentPublishingService = Depends(get_agent_publishing_service),
) -> PublishAgentVersionResponseBody:
    """Publish a new immutable version for an existing agent."""
    try:
        published = await publishing_service.publish_agent_version(
            session,
            PublishAgentVersionRequest(
                agent_id=agent_id,
                source_snapshot_id=payload.source_snapshot_id,
                runtime_metadata=payload.runtime_metadata,
            ),
            principal_id=principal_id,
            api_key_id=api_key_id,
            user_id=user_id,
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
    except PreparedRuntimeBuildError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except PreparedRuntimeBuildPlatformError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ManifestValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return PublishAgentVersionResponseBody(
        agent_id=published.agent_id,
        version_id=published.version_id,
        agent_url=_build_agent_url(request, published.agent_id),
    )


@router.get("/{agent_id}/versions", response_model=AgentVersionsResponseBody)
async def list_agent_versions(
    agent_id: str,
    session: AsyncSession = Depends(get_db_session),
    principal_id: str = Depends(get_principal_id),
    publishing_service: AgentPublishingService = Depends(get_agent_publishing_service),
) -> AgentVersionsResponseBody:
    """List published versions for one non-deleted agent."""
    try:
        return await publishing_service.list_agent_versions(
            session,
            agent_id=agent_id,
            principal_id=principal_id,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get(
    "/{agent_id}/versions/{version_id}",
    response_model=AgentVersionDetailResponseBody,
)
async def get_agent_version(
    agent_id: str,
    version_id: str,
    session: AsyncSession = Depends(get_db_session),
    principal_id: str = Depends(get_principal_id),
    publishing_service: AgentPublishingService = Depends(get_agent_publishing_service),
) -> AgentVersionDetailResponseBody:
    """Return metadata for one published version."""
    try:
        return await publishing_service.get_agent_version(
            session,
            agent_id=agent_id,
            version_id=version_id,
            principal_id=principal_id,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get(
    "/{agent_id}/model-backend",
    response_model=AgentModelBackendResponseBody,
)
async def get_agent_model_backend(
    agent_id: str,
    session: AsyncSession = Depends(get_db_session),
    principal_id: str = Depends(get_principal_id),
    publishing_service: AgentPublishingService = Depends(get_agent_publishing_service),
) -> AgentModelBackendResponseBody:
    """Return the active model backend for one agent."""
    try:
        return await publishing_service.get_agent_model_backend(
            session,
            agent_id=agent_id,
            principal_id=principal_id,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ManifestValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put(
    "/{agent_id}/model-backend",
    response_model=AgentModelBackendResponseBody,
)
async def put_agent_model_backend(
    agent_id: str,
    payload: AgentModelBackendPayload,
    session: AsyncSession = Depends(get_db_session),
    principal_id: str = Depends(get_principal_id),
    api_key_id: str = Depends(get_api_key_id),
    user_id: str = Depends(get_api_key_user_id),
    publishing_service: AgentPublishingService = Depends(get_agent_publishing_service),
) -> AgentModelBackendResponseBody:
    """Publish a new active version with an updated model backend."""
    try:
        return await publishing_service.update_agent_model_backend(
            session,
            agent_id=agent_id,
            principal_id=principal_id,
            backend=_model_backend_from_payload(payload),
            api_key_id=api_key_id,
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
    "/{agent_id}/versions/{version_id}/bundle",
    response_model=BundleFileTreeResponseBody,
)
async def list_agent_version_bundle_files(
    agent_id: str,
    version_id: str,
    session: AsyncSession = Depends(get_db_session),
    principal_id: str = Depends(get_principal_id),
    publishing_service: AgentPublishingService = Depends(get_agent_publishing_service),
) -> BundleFileTreeResponseBody:
    """List files in one version's uploaded source bundle."""
    try:
        return await publishing_service.list_agent_version_bundle_files(
            session,
            agent_id=agent_id,
            version_id=version_id,
            principal_id=principal_id,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get(
    "/{agent_id}/versions/{version_id}/bundle/file",
    response_model=BundleFileContentResponseBody,
)
async def get_agent_version_bundle_file(
    agent_id: str,
    version_id: str,
    path: str,
    session: AsyncSession = Depends(get_db_session),
    principal_id: str = Depends(get_principal_id),
    publishing_service: AgentPublishingService = Depends(get_agent_publishing_service),
) -> BundleFileContentResponseBody:
    """Return one UTF-8 file from a version's uploaded source bundle."""
    try:
        return await publishing_service.get_agent_version_bundle_file(
            session,
            agent_id=agent_id,
            version_id=version_id,
            path=path,
            principal_id=principal_id,
        )
    except (AgentNotFoundError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{agent_id}/webhook", response_model=AgentWebhookConfigResponseBody)
async def get_agent_webhook(
    agent_id: str,
    session: AsyncSession = Depends(get_db_session),
    principal_id: str = Depends(get_principal_id),
    webhook_service: AgentWebhookService = Depends(get_agent_webhook_service),
) -> AgentWebhookConfigResponseBody:
    """Return the webhook config for one agent."""
    try:
        config = await webhook_service.get_config(
            session,
            agent_id=agent_id,
            principal_id=principal_id,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return AgentWebhookConfigResponseBody.model_validate(config, from_attributes=True)


@router.put("/{agent_id}/webhook", response_model=AgentWebhookConfigResponseBody)
async def put_agent_webhook(
    agent_id: str,
    payload: AgentWebhookConfigPayload,
    session: AsyncSession = Depends(get_db_session),
    principal_id: str = Depends(get_principal_id),
    webhook_service: AgentWebhookService = Depends(get_agent_webhook_service),
) -> AgentWebhookConfigResponseBody:
    """Create or update the webhook config for one agent."""
    try:
        config = await webhook_service.upsert_config(
            session,
            agent_id=agent_id,
            principal_id=principal_id,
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


@router.delete("/{agent_id}/webhook", response_model=AgentWebhookConfigResponseBody)
async def delete_agent_webhook(
    agent_id: str,
    session: AsyncSession = Depends(get_db_session),
    principal_id: str = Depends(get_principal_id),
    webhook_service: AgentWebhookService = Depends(get_agent_webhook_service),
) -> AgentWebhookConfigResponseBody:
    """Clear the webhook config for one agent."""
    try:
        config = await webhook_service.delete_config(
            session,
            agent_id=agent_id,
            principal_id=principal_id,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return AgentWebhookConfigResponseBody.model_validate(config, from_attributes=True)


@router.post(
    "/{agent_id}/webhook/rotate-secret",
    response_model=AgentWebhookConfigResponseBody,
)
async def rotate_agent_webhook_secret(
    agent_id: str,
    session: AsyncSession = Depends(get_db_session),
    principal_id: str = Depends(get_principal_id),
    webhook_service: AgentWebhookService = Depends(get_agent_webhook_service),
) -> AgentWebhookConfigResponseBody:
    """Rotate and return the webhook signing secret once."""
    try:
        config = await webhook_service.rotate_secret(
            session,
            agent_id=agent_id,
            principal_id=principal_id,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return AgentWebhookConfigResponseBody.model_validate(config, from_attributes=True)


@router.delete("/{agent_id}", response_model=AgentResponseBody)
async def delete_agent(
    agent_id: str,
    session: AsyncSession = Depends(get_db_session),
    principal_id: str = Depends(get_principal_id),
    publishing_service: AgentPublishingService = Depends(get_agent_publishing_service),
) -> AgentResponseBody:
    """Soft-delete one agent owned by the caller. Idempotent."""
    try:
        deleted = await publishing_service.delete_agent(
            session,
            agent_id=agent_id,
            principal_id=principal_id,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return AgentResponseBody.model_validate(deleted, from_attributes=True)


@router.get(
    "/{agent_id}/sessions",
    response_model=AgentSessionsResponseBody,
)
async def list_agent_sessions(
    agent_id: str,
    principal_id: str = Depends(get_principal_id),
    session: AsyncSession = Depends(get_db_session),
    session_service: SessionService = Depends(get_session_service),
) -> AgentSessionsResponseBody:
    """List session summaries for one agent owned by the caller."""
    try:
        return await session_service.list_agent_sessions(
            session,
            agent_id,
            principal_id=principal_id,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.post(
    "/{agent_id}/sessions",
    response_model=SessionResponseBody,
    status_code=status.HTTP_201_CREATED,
)
async def create_session(
    agent_id: str,
    payload: CreateSessionPayload | None = None,
    principal_id: str = Depends(get_principal_id),
    user_id: str = Depends(get_api_key_user_id),
    session: AsyncSession = Depends(get_db_session),
    session_service: SessionService = Depends(get_session_service),
) -> SessionResponseBody:
    """Create a session from the agent version active at request time."""
    return await _create_agent_session(
        agent_id=agent_id,
        payload=payload,
        principal_id=principal_id,
        user_id=user_id,
        session=session,
        session_service=session_service,
    )


@router.post(
    "/{agent_id}/messages",
    response_model=SendSessionEventResponseBody,
    status_code=status.HTTP_201_CREATED,
)
async def create_session_and_send_message(
    agent_id: str,
    payload: SendAgentMessagePayload,
    principal_id: str = Depends(get_principal_id),
    user_id: str = Depends(get_api_key_user_id),
    session: AsyncSession = Depends(get_db_session),
    session_service: SessionService = Depends(get_session_service),
    message_service: MessageService = Depends(get_message_service),
    temporal_client: TemporalClientLike = Depends(get_temporal_client),
    settings: Settings = Depends(get_app_settings),
) -> SendSessionEventResponseBody:
    """Create a new session for an agent and submit its first user message."""
    try:
        require_temporal_client(temporal_client)
    except TemporalNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    created = await _create_agent_session(
        agent_id=agent_id,
        payload=payload.session,
        principal_id=principal_id,
        user_id=user_id,
        session=session,
        session_service=session_service,
    )
    event_payload = UserMessageEventPayload(
        type="user.message",
        content=payload.content,
        metadata=payload.metadata,
    )
    return await append_session_event_and_wake_workflow(
        session_id=created.id,
        payload=event_payload,
        principal_id=principal_id,
        session=session,
        message_service=message_service,
        session_service=session_service,
        temporal_client=temporal_client,
        settings=settings,
    )


async def _create_agent_session(
    *,
    agent_id: str,
    payload: CreateSessionPayload | None,
    principal_id: str,
    user_id: str | None,
    session: AsyncSession,
    session_service: SessionService,
) -> SessionResponseBody:
    """Create a session and translate expected service errors to HTTP errors."""
    try:
        return await session_service.create_session(
            session=session,
            agent_id=agent_id,
            principal_id=principal_id,
            user_id=user_id,
            name=None if payload is None else payload.name,
            storage_binding_id=(
                None if payload is None else payload.storage_binding_id
            ),
            version_id=None if payload is None else payload.version_id,
            runtime_secrets=None if payload is None else payload.secrets,
            llm_id=None if payload is None else payload.llm_id,
            llm_api_key=None if payload is None else payload.llm_api_key,
            internet_access=None if payload is None else payload.internet_access,
            metadata=None if payload is None else payload.metadata,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except VersionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except StorageBindingNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except StorageBindingAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except StorageBindingValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _model_backend_from_payload(payload: AgentModelBackendPayload):
    if payload.kind == "direct":
        return direct_model_backend()
    if payload.router_id is None:
        raise HTTPException(
            status_code=400,
            detail="router_id is required when kind is 'router'.",
        )
    return router_model_backend(payload.router_id)


def _build_agent_url(request: Request, agent_id: str) -> str:
    configured_base_url = request.app.state.settings.public_api_base_url
    base_url = configured_base_url or str(request.base_url).rstrip("/")
    return f"{base_url}{PUBLIC_API_PREFIX}/agents/{agent_id}"
