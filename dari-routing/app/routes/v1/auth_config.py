"""Browser auth configuration routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from app.dependencies import get_app_settings
from app.schemas.auth_config import AuthConfigResponseBody
from app.settings import Settings

router = APIRouter(tags=["auth"])


@router.get("/auth/config", response_model=AuthConfigResponseBody)
async def get_auth_config(
    settings: Settings = Depends(get_app_settings),
) -> AuthConfigResponseBody:
    """Return public Supabase configuration for routing dashboard login."""
    if (
        not settings.supabase_login_configured
        or settings.supabase_url is None
        or settings.supabase_publishable_key is None
    ):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Supabase browser auth is not configured.",
        )
    return AuthConfigResponseBody(
        supabase_url=settings.supabase_url,
        supabase_publishable_key=settings.supabase_publishable_key,
        providers=["google", "email"],
    )
