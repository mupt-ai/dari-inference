"""Platform admin routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import AdminService
from agent_host.contracts import (
    AdminAgentSummaryResponseBody,
    AdminCreditGrantResponseBody,
    AdminGrantCreditsPayload,
    AdminOrganizationDetailResponseBody,
    AdminOrganizationSearchResponseBody,
    AdminOrganizationSummaryResponseBody,
    AdminUpdateOrganizationLimitsPayload,
    AdminUserSummaryResponseBody,
)
from app.dependencies import get_admin_service, get_admin_user_id, get_db_session

router = APIRouter(prefix="/admin", tags=["admin"])


def _organization_body(organization) -> AdminOrganizationSummaryResponseBody:
    return AdminOrganizationSummaryResponseBody(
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
        outstanding_message_limit=organization.outstanding_message_limit,
        agent_count=organization.agent_count,
        session_count=organization.session_count,
    )


def _user_body(user) -> AdminUserSummaryResponseBody:
    return AdminUserSummaryResponseBody(
        user_id=user.user_id,
        email=user.email,
        display_name=user.display_name,
        created_at=user.created_at,
        session_count=user.session_count,
        total_cost_usd=user.total_cost_usd,
    )


def _agent_body(agent) -> AdminAgentSummaryResponseBody:
    return AdminAgentSummaryResponseBody(
        id=agent.id,
        name=agent.name,
        organization_id=agent.organization_id,
        organization_name=agent.organization_name,
        created_at=agent.created_at,
        deleted_at=agent.deleted_at,
        total_cost_usd=agent.total_cost_usd,
        session_count=agent.session_count,
    )


@router.get("/organizations/search", response_model=AdminOrganizationSearchResponseBody)
async def search_admin_organizations(
    q: str = Query(min_length=1),
    limit: int = Query(default=20, ge=1, le=50),
    include_deleted: bool = Query(default=False),
    _admin_user_id: str = Depends(get_admin_user_id),
    session: AsyncSession = Depends(get_db_session),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminOrganizationSearchResponseBody:
    """Search organizations by name, slug, id, or creator email."""
    organizations = await admin_service.search_organizations(
        session,
        query=q,
        limit=limit,
        include_deleted=include_deleted,
    )
    return AdminOrganizationSearchResponseBody(
        organizations=[_organization_body(org) for org in organizations]
    )


@router.get(
    "/organizations/{organization_id}",
    response_model=AdminOrganizationDetailResponseBody,
)
async def get_admin_organization_detail(
    organization_id: str,
    _admin_user_id: str = Depends(get_admin_user_id),
    session: AsyncSession = Depends(get_db_session),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminOrganizationDetailResponseBody:
    """Return admin dashboard data for one organization."""
    try:
        detail = await admin_service.get_organization_detail(
            session,
            organization_id=organization_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return AdminOrganizationDetailResponseBody(
        organization=_organization_body(detail.organization),
        users=[_user_body(user) for user in detail.users],
        agents=[_agent_body(agent) for agent in detail.agents],
    )


@router.patch(
    "/organizations/{organization_id}/limits",
    response_model=AdminOrganizationSummaryResponseBody,
)
async def update_admin_organization_limits(
    organization_id: str,
    payload: AdminUpdateOrganizationLimitsPayload,
    _admin_user_id: str = Depends(get_admin_user_id),
    session: AsyncSession = Depends(get_db_session),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminOrganizationSummaryResponseBody:
    """Update admin-managed organization limits."""
    try:
        organization = await admin_service.update_organization_limits(
            session,
            organization_id=organization_id,
            outstanding_message_limit=payload.outstanding_message_limit,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _organization_body(organization)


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
