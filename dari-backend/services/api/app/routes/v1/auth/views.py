"""Browser-auth bootstrap routes for the CLI."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import OrganizationService
from agent_host.contracts import (
    AuthConfigResponseBody,
    AuthUserInfoResponseBody,
    BootstrapUserRequest,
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
    if settings.supabase_url is None or settings.supabase_publishable_key is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Supabase auth is not fully configured.",
        )
    return AuthConfigResponseBody(
        supabase_url=settings.supabase_url,
        supabase_publishable_key=settings.supabase_publishable_key,
        providers=["google", "email"],
        web_app_url=settings.web_app_url,
    )


@router.get("/auth/userinfo", response_model=AuthUserInfoResponseBody)
async def get_auth_userinfo(
    verified_user: VerifiedSupabaseUser = Depends(get_verified_user),
) -> AuthUserInfoResponseBody:
    """Return verified identity claims without bootstrapping a platform account."""
    return AuthUserInfoResponseBody(
        auth_subject=verified_user.subject,
        email=verified_user.email,
        display_name=verified_user.display_name,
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
                email_verified=verified_user.email_verified,
            ),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return BootstrapUserResponseBody(
        user_id=bootstrapped.user_id,
        email=bootstrapped.email,
        display_name=bootstrapped.display_name,
        organizations=[
            OrganizationResponseBody.model_validate(
                organization,
                from_attributes=True,
            )
            for organization in bootstrapped.organizations
        ],
        is_admin=bootstrapped.is_admin,
    )
