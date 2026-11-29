"""Internal routes Dari Link's hosted sign-in uses to store users."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import OrganizationService
from agent_host.contracts import BootstrapUserRequest
from app.dependencies import (
    get_app_settings,
    get_db_session,
    get_organization_service,
    require_internal_token,
)
from app.settings import Settings

router = APIRouter(prefix="/internal/link", tags=["internal-link"])


class LinkPhoneUserBody(BaseModel):
    """A Supabase user the Link page just verified by a texted code."""

    supabase_user_id: str = Field(min_length=1)
    phone: str = Field(pattern=r"^\+[1-9]\d{6,14}$")


class LinkPhoneUserResponseBody(BaseModel):
    """The Dari user, which is the Link sign-in's subject."""

    user_id: str


@router.post("/phone-users", response_model=LinkPhoneUserResponseBody)
async def find_or_create_phone_user(
    payload: LinkPhoneUserBody,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
    organization_service: OrganizationService = Depends(get_organization_service),
) -> LinkPhoneUserResponseBody:
    """Find or create the user, as the app's first sign-in would."""
    require_internal_token(settings, internal_token)
    try:
        user = await organization_service.bootstrap_user(
            session,
            BootstrapUserRequest(
                supabase_user_id=payload.supabase_user_id,
                email=None,
                phone=payload.phone,
            ),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return LinkPhoneUserResponseBody(user_id=user.user_id)
