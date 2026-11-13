"""Shared FastAPI dependencies for the API service."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
import secrets
from typing import Optional

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
import jwt

from agent_host.application import (
    AdminService,
    AuthenticatedOrganizationApiKey,
    BillingService,
    CostEventService,
    EvalService,
    OrganizationCredentialOAuthService,
    OrganizationCredentialService,
    OrganizationMemberService,
    OrganizationService,
    ModelRouterService,
    RoutingActivityService,
    RoutingConversationService,
    RoutingConversationTitleService,
    RoutingRequestLogService,
    UserErasureService,
)
from agent_host.application.organizations import (
    API_KEY_TYPE_DREAMER,
    API_KEY_TYPE_MANAGEMENT,
)
from agent_host.execution import CodexSubscriptionRecovery, RoutingUsageRecorder
from app.auth import SupabaseJwtVerifier, VerifiedSupabaseUser
from app.settings import Settings, get_settings

bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True, slots=True)
class OrganizationRouteAuthContext:
    """Authenticated caller context for one organization-scoped route."""

    organization_id: str
    user_id: str
    # A dreamer key: conversation reads see only the user's own.
    own_conversations_only: bool = False


def get_app_settings(request: Request) -> Settings:
    """Return the settings object attached during application startup."""
    settings = getattr(request.app.state, "settings", None)
    if settings is None:
        return get_settings()
    return settings


def get_bearer_token(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
) -> Optional[str]:
    """Extract the bearer token without enforcing its presence."""
    if credentials is None:
        return None
    return credentials.credentials


def require_bearer_token(token: Optional[str] = Depends(get_bearer_token)) -> str:
    """Enforce the documented Bearer auth shape for public API routes."""
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid API key",
        )
    return token


def require_user_bearer_token(token: Optional[str] = Depends(get_bearer_token)) -> str:
    """Enforce the documented Bearer auth shape for user management routes."""
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid user session",
        )
    return token


def get_db_session_factory(request: Request) -> async_sessionmaker[AsyncSession]:
    """Return the configured async database session factory."""
    session_factory = getattr(request.app.state, "db_session_factory", None)
    if session_factory is None:
        raise RuntimeError("Database session factory is not configured.")

    if not isinstance(session_factory, async_sessionmaker):
        raise RuntimeError("Invalid database session factory configured.")
    return session_factory


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Yield a request-scoped async database session."""
    session_factory = get_db_session_factory(request)
    async with session_factory() as session:
        yield session


def get_supabase_jwt_verifier(request: Request) -> SupabaseJwtVerifier:
    """Return the configured Supabase JWT verifier."""
    verifier = getattr(request.app.state, "supabase_jwt_verifier", None)
    if verifier is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Supabase auth is not configured.",
        )
    return verifier


def get_admin_service(request: Request) -> AdminService:
    """Return the platform admin application service."""
    service = getattr(request.app.state, "admin_service", None)
    if service is None:
        raise RuntimeError("Admin service is not configured.")
    return service


def get_user_erasure_service(request: Request) -> UserErasureService:
    """Return the platform admin user erasure service."""
    service = getattr(request.app.state, "user_erasure_service", None)
    if service is None:
        raise RuntimeError("User erasure service is not configured.")
    return service


def get_organization_service(request: Request) -> OrganizationService:
    """Return the shared organization application service."""
    service = getattr(request.app.state, "organization_service", None)
    if service is None:
        raise RuntimeError("Organization service is not configured.")
    return service


def get_organization_member_service(
    organization_service: OrganizationService = Depends(get_organization_service),
) -> OrganizationMemberService:
    """Build the active-membership service around the configured org service."""
    return OrganizationMemberService(organization_service)


def get_organization_credential_service(
    request: Request,
) -> OrganizationCredentialService:
    """Return the shared organization credential application service."""
    service = getattr(request.app.state, "organization_credential_service", None)
    if service is None:
        raise RuntimeError("Organization credential service is not configured.")
    return service


def get_organization_credential_oauth_service(
    request: Request,
) -> OrganizationCredentialOAuthService:
    """Return the subscription OAuth credential application service."""
    service = getattr(request.app.state, "organization_credential_oauth_service", None)
    if service is None:
        raise RuntimeError("Organization credential OAuth service is not configured.")
    return service


def get_codex_subscription_recovery(request: Request) -> CodexSubscriptionRecovery:
    """Return the ChatGPT subscription usage and banked-reset reconciler."""
    service = getattr(request.app.state, "codex_subscription_recovery", None)
    if service is None:
        raise RuntimeError("Codex subscription recovery is not configured.")
    return service


def get_model_router_service(request: Request) -> ModelRouterService:
    """Return the org-scoped model router service."""
    service = getattr(request.app.state, "model_router_service", None)
    if service is None:
        raise RuntimeError("Model router service is not configured.")
    return service


def get_routing_activity_service(request: Request) -> RoutingActivityService:
    """Return the organization routing-activity read service."""
    service = getattr(request.app.state, "routing_activity_service", None)
    if service is None:
        raise RuntimeError("Routing activity service is not configured.")
    return service


def get_routing_conversation_service(request: Request) -> RoutingConversationService:
    """Return the organization routing-conversation read service."""
    service = getattr(request.app.state, "routing_conversation_service", None)
    if service is None:
        raise RuntimeError("Routing conversation service is not configured.")
    return service


def get_routing_conversation_title_service(
    request: Request,
) -> RoutingConversationTitleService | None:
    """Return conversation-title operations when routing logs are configured."""
    return getattr(request.app.state, "routing_conversation_title_service", None)


def get_routing_request_log_service(
    request: Request,
) -> RoutingRequestLogService | None:
    """Return the routing request log service, or None when unconfigured.

    Missing ROUTING_LOG_BUCKET configuration must fail explicitly at the
    route (after internal auth) rather than silently dropping reports.
    """
    return getattr(request.app.state, "routing_request_log_service", None)


def require_internal_token(settings: Settings, internal_token: str | None) -> None:
    """Authenticate one routing-runtime call with the shared internal token."""
    if not settings.routing_internal_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Routing internal auth is not configured.",
        )
    if internal_token is None or not secrets.compare_digest(
        internal_token, settings.routing_internal_token
    ):
        raise HTTPException(
            status_code=401, detail="Missing or invalid internal token."
        )


def get_eval_service(request: Request) -> EvalService:
    """Return the org-visible eval scorecard service."""
    service = getattr(request.app.state, "eval_service", None)
    if service is None:
        raise RuntimeError("Eval service is not configured.")
    return service


async def get_api_key_auth_context(
    request: Request,
    token: str = Depends(require_bearer_token),
    organization_service: OrganizationService = Depends(get_organization_service),
) -> AuthenticatedOrganizationApiKey:
    """Resolve one presented org API key into an auth context.

    The inline last_used_at update is skipped when the stored timestamp is
    less than one minute old, so the usual request avoids a database write.
    Persistence completes before the response and does not depend on in-process
    post-response work.
    """
    session_factory = get_db_session_factory(request)
    async with session_factory() as session:
        return await _authenticate_organization_api_key(
            request=request,
            session=session,
            organization_service=organization_service,
            token=token,
        )


async def _authenticate_organization_api_key(
    *,
    request: Request,
    session: AsyncSession,
    organization_service: OrganizationService,
    token: str,
    accept_dreamer: bool = False,
) -> AuthenticatedOrganizationApiKey:
    resolved = await organization_service.authenticate_api_key(
        session,
        plaintext_key=token,
        required_key_type=None if accept_dreamer else API_KEY_TYPE_MANAGEMENT,
    )
    if resolved is not None and resolved.key_type not in (
        API_KEY_TYPE_MANAGEMENT,
        API_KEY_TYPE_DREAMER,
    ):
        resolved = None
    if (
        resolved is None
        and get_app_settings(request).allow_test_api_keys
        and not _looks_like_jwt(token)
    ):
        resolved = await organization_service.ensure_test_api_key(
            session,
            plaintext_key=token,
        )
    if resolved is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid API key",
        )
    await organization_service.sync_posthog_identity(
        session,
        user_id=resolved.effective_user_id,
        organization_id=resolved.organization_id,
    )
    return resolved


def get_principal_id(
    auth_context: AuthenticatedOrganizationApiKey = Depends(get_api_key_auth_context),
) -> str:
    """Return the organization ID resolved from the presented org API key."""
    return auth_context.organization_id


def get_verified_user(
    token: str = Depends(require_user_bearer_token),
    verifier: SupabaseJwtVerifier = Depends(get_supabase_jwt_verifier),
) -> VerifiedSupabaseUser:
    """Verify the presented Supabase user JWT."""
    try:
        return verifier.verify_access_token(token)
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid user session",
        ) from exc


async def get_admin_user_id(
    session: AsyncSession = Depends(get_db_session),
    verified_user: VerifiedSupabaseUser = Depends(get_verified_user),
    admin_service: AdminService = Depends(get_admin_service),
) -> str:
    """Resolve the local user ID for a verified platform admin."""
    try:
        return await admin_service.require_admin_user_id(
            session,
            supabase_user_id=verified_user.subject,
            email=verified_user.email,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


async def get_current_user_id(
    session: AsyncSession = Depends(get_db_session),
    verified_user: VerifiedSupabaseUser = Depends(get_verified_user),
    organization_service: OrganizationService = Depends(get_organization_service),
) -> str:
    """Resolve the local user ID for a verified Supabase subject."""
    try:
        return await organization_service.require_user_id(
            session,
            supabase_user_id=verified_user.subject,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


async def get_organization_route_auth_context(
    organization_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
    token: str | None = Depends(get_bearer_token),
    organization_service: OrganizationService = Depends(get_organization_service),
) -> OrganizationRouteAuthContext:
    """Resolve auth for routes under /organizations/{organization_id}."""
    return await _organization_route_auth_context(
        organization_id,
        request,
        session,
        token,
        organization_service,
        accept_dreamer=False,
    )


async def get_conversation_reader_auth_context(
    organization_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
    token: str | None = Depends(get_bearer_token),
    organization_service: OrganizationService = Depends(get_organization_service),
) -> OrganizationRouteAuthContext:
    """Like get_organization_route_auth_context, but a dreamer key also reads
    its user's own conversations."""
    return await _organization_route_auth_context(
        organization_id,
        request,
        session,
        token,
        organization_service,
        accept_dreamer=True,
    )


async def _organization_route_auth_context(
    organization_id: str,
    request: Request,
    session: AsyncSession,
    token: str | None,
    organization_service: OrganizationService,
    *,
    accept_dreamer: bool,
) -> OrganizationRouteAuthContext:
    """Resolve auth for routes under /organizations/{organization_id}.

    The dashboard calls these routes with a Supabase user JWT and an explicit
    organization ID. CLI management commands call the same routes with an org
    API key and the reserved organization ID "current", so the server can infer
    the organization from the key without the CLI ever reading or sending a JWT.
    Org API keys are deliberately accepted only through the "current" shortcut.
    """
    if not token:
        detail = (
            "Missing or invalid API key"
            if organization_id == "current"
            else "Missing or invalid user session"
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=detail,
        )

    if organization_id == "current":
        resolved = await _authenticate_organization_api_key(
            request=request,
            session=session,
            organization_service=organization_service,
            token=token,
            accept_dreamer=accept_dreamer,
        )
        return OrganizationRouteAuthContext(
            organization_id=resolved.organization_id,
            user_id=resolved.effective_user_id,
            own_conversations_only=resolved.key_type == API_KEY_TYPE_DREAMER,
        )

    if not _looks_like_jwt(token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid user session",
        )
    try:
        verified_user = get_supabase_jwt_verifier(request).verify_access_token(token)
        user_id = await organization_service.require_user_id(
            session,
            supabase_user_id=verified_user.subject,
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid user session",
        ) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return OrganizationRouteAuthContext(
        organization_id=organization_id,
        user_id=user_id,
    )


def get_cost_event_service(request: Request) -> CostEventService:
    """Return the shared cost-event application service."""
    service = getattr(request.app.state, "cost_event_service", None)
    if service is None:
        raise RuntimeError("Cost event service is not configured.")
    return service


def get_routing_usage_recorder(request: Request) -> RoutingUsageRecorder:
    """Return the routing-API usage cost recorder."""
    recorder = getattr(request.app.state, "routing_usage_recorder", None)
    if recorder is None:
        raise RuntimeError("Routing usage recorder is not configured.")
    return recorder


def get_billing_service(request: Request) -> BillingService:
    """Return the shared billing application service."""
    service = getattr(request.app.state, "billing_service", None)
    if service is None:
        raise RuntimeError("Billing service is not configured.")
    return service


def _looks_like_jwt(token: str) -> bool:
    return token.count(".") == 2
