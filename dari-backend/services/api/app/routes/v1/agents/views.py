"""Public agent routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    AgentAccessError,
    AgentNotFoundError,
    AgentPublishingService,
    AgentSummary,
    AgentWebhookConfig,
    AgentWebhookService,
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
)
from agent_host.contracts import (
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
    PublishAgentVersionRequest,
    PublishAgentVersionResponseBody,
    SessionResponseBody,
)
from app.constants import PUBLIC_API_PREFIX
from app.dependencies import (
    get_agent_publishing_service,
    get_agent_webhook_service,
    get_api_key_id,
    get_api_key_user_id,
    get_db_session,
    get_principal_id,
    get_session_service,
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
        agents=[build_agent_response(summary) for summary in summaries]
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
    """Return the function-call webhook config for one agent."""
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
    return build_webhook_config_response(config)


@router.put("/{agent_id}/webhook", response_model=AgentWebhookConfigResponseBody)
async def put_agent_webhook(
    agent_id: str,
    payload: AgentWebhookConfigPayload,
    session: AsyncSession = Depends(get_db_session),
    principal_id: str = Depends(get_principal_id),
    webhook_service: AgentWebhookService = Depends(get_agent_webhook_service),
) -> AgentWebhookConfigResponseBody:
    """Create or update the function-call webhook config for one agent."""
    try:
        config = await webhook_service.upsert_config(
            session,
            agent_id=agent_id,
            principal_id=principal_id,
            webhook_url=payload.webhook_url,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return build_webhook_config_response(config)


@router.delete("/{agent_id}/webhook", response_model=AgentWebhookConfigResponseBody)
async def delete_agent_webhook(
    agent_id: str,
    session: AsyncSession = Depends(get_db_session),
    principal_id: str = Depends(get_principal_id),
    webhook_service: AgentWebhookService = Depends(get_agent_webhook_service),
) -> AgentWebhookConfigResponseBody:
    """Clear the function-call webhook config for one agent."""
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
    return build_webhook_config_response(config)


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
    return build_webhook_config_response(config)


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
    return build_agent_response(deleted)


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
    try:
        created = await session_service.create_session(
            session=session,
            agent_id=agent_id,
            principal_id=principal_id,
            user_id=user_id,
            name=None if payload is None else payload.name,
            storage_binding_id=(
                None if payload is None else payload.storage_binding_id
            ),
            runtime_secrets=None if payload is None else payload.secrets,
            llm_api_key=None if payload is None else payload.llm_api_key,
            internet_access=None if payload is None else payload.internet_access,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except StorageBindingNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except StorageBindingAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except StorageBindingValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return created


def _build_agent_url(request: Request, agent_id: str) -> str:
    configured_base_url = request.app.state.settings.public_api_base_url
    base_url = configured_base_url or str(request.base_url).rstrip("/")
    return f"{base_url}{PUBLIC_API_PREFIX}/agents/{agent_id}"


def build_agent_response(summary: AgentSummary) -> AgentResponseBody:
    return AgentResponseBody(
        id=summary.id,
        name=summary.name,
        active_version_id=summary.active_version_id,
        created_at=summary.created_at,
        deleted_at=summary.deleted_at,
    )


def build_webhook_config_response(
    config: AgentWebhookConfig,
) -> AgentWebhookConfigResponseBody:
    return AgentWebhookConfigResponseBody(
        webhook_url=config.webhook_url,
        signing_enabled=config.signing_enabled,
        signing_secret=config.signing_secret,
    )
