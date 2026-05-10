"""Browser-auth bootstrap routes for the CLI."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import OrganizationService
from agent_host.contracts import (
    AuthConfigResponseBody,
    BootstrapUserRequest,
    BootstrapUserResponse,
    BootstrapUserResponseBody,
    OrganizationResponseBody,
)
from app.auth import VerifiedSupabaseUser
from app.dependencies import (
    get_app_settings,
    get_db_session,
    get_organization_service,
    get_verified_user,
)
from app.settings import Settings

router = APIRouter(tags=["auth"])


@router.get("/auth/config", response_model=AuthConfigResponseBody)
async def get_auth_config(
    settings: Settings = Depends(get_app_settings),
) -> AuthConfigResponseBody:
    """Return the browser-login configuration needed by the CLI."""
    if not settings.supabase_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Supabase auth is not configured.",
        )
    assert settings.supabase_url is not None
    assert settings.supabase_publishable_key is not None
    return AuthConfigResponseBody(
        supabase_url=settings.supabase_url,
        supabase_publishable_key=settings.supabase_publishable_key,
        providers=["google"],
    )


@router.post("/me/bootstrap", response_model=BootstrapUserResponseBody)
async def bootstrap_user(
    session: AsyncSession = Depends(get_db_session),
    verified_user: VerifiedSupabaseUser = Depends(get_verified_user),
    organization_service: OrganizationService = Depends(get_organization_service),
) -> BootstrapUserResponseBody:
    """Upsert the authenticated user locally and ensure a first org exists."""
    try:
        bootstrapped = await organization_service.bootstrap_user(
            session,
            BootstrapUserRequest(
                supabase_user_id=verified_user.subject,
                email=verified_user.email,
                display_name=verified_user.display_name,
            ),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _build_bootstrap_response(bootstrapped)


def _build_bootstrap_response(
    response: BootstrapUserResponse,
) -> BootstrapUserResponseBody:
    return BootstrapUserResponseBody(
        user_id=response.user_id,
        email=response.email,
        display_name=response.display_name,
        organizations=[
            OrganizationResponseBody(
                id=organization.id,
                name=organization.name,
                slug=organization.slug,
                role=organization.role,
                created_at=organization.created_at,
                outstanding_message_limit=organization.outstanding_message_limit,
                is_personal=organization.is_personal,
            )
            for organization in response.organizations
        ],
        is_admin=response.is_admin,
    )
