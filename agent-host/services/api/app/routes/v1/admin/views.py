"""Platform admin routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import AdminService
from agent_host.contracts import (
    AdminAgentSummaryResponseBody,
    AdminCreditGrantResponseBody,
    AdminGrantCreditsPayload,
    AdminOrganizationSummaryResponseBody,
    AdminOverviewResponseBody,
    AdminUserSummaryResponseBody,
)
from app.dependencies import get_admin_service, get_admin_user_id, get_db_session

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/overview", response_model=AdminOverviewResponseBody)
async def get_admin_overview(
    _admin_user_id: str = Depends(get_admin_user_id),
    session: AsyncSession = Depends(get_db_session),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminOverviewResponseBody:
    """Return platform-wide admin dashboard data."""
    overview = await admin_service.get_overview(session)
    return AdminOverviewResponseBody(
        users=[
            AdminUserSummaryResponseBody(
                user_id=user.user_id,
                email=user.email,
                display_name=user.display_name,
                created_at=user.created_at,
                organization_count=user.organization_count,
                agent_count=user.agent_count,
                session_count=user.session_count,
                total_cost_usd=user.total_cost_usd,
            )
            for user in overview.users
        ],
        organizations=[
            AdminOrganizationSummaryResponseBody(
                id=organization.id,
                name=organization.name,
                slug=organization.slug,
                created_by_user_id=organization.created_by_user_id,
                created_by_email=organization.created_by_email,
                created_at=organization.created_at,
                deleted_at=organization.deleted_at,
                credit_granted_usd=organization.credit_granted_usd,
                credit_used_usd=organization.credit_used_usd,
                credit_remaining_usd=organization.credit_remaining_usd,
                agent_count=organization.agent_count,
                session_count=organization.session_count,
            )
            for organization in overview.organizations
        ],
        agents=[
            AdminAgentSummaryResponseBody(
                id=agent.id,
                name=agent.name,
                organization_id=agent.organization_id,
                organization_name=agent.organization_name,
                created_at=agent.created_at,
                deleted_at=agent.deleted_at,
                total_cost_usd=agent.total_cost_usd,
                session_count=agent.session_count,
            )
            for agent in overview.agents
        ],
    )


@router.post("/credits", response_model=AdminCreditGrantResponseBody, status_code=201)
async def grant_admin_credits(
    payload: AdminGrantCreditsPayload,
    admin_user_id: str = Depends(get_admin_user_id),
    session: AsyncSession = Depends(get_db_session),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminCreditGrantResponseBody:
    """Grant credits to an organization."""
    try:
        grant = await admin_service.grant_credits(
            session,
            organization_id=payload.organization_id,
            amount_usd=payload.amount_usd,
            note=payload.note,
            expires_at=payload.expires_at,
            created_by_user_id=admin_user_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return AdminCreditGrantResponseBody(
        id=grant.id,
        organization_id=grant.organization_id,
        amount_usd=grant.amount_usd,
        note=grant.note,
        expires_at=grant.expires_at,
        created_at=grant.created_at,
        created_by_user_id=grant.created_by_user_id,
    )
