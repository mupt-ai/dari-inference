"""Platform admin routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import AdminService, OrganizationService
from agent_host.domain import UserAccessStatus
from agent_host.contracts import (
    AdminAccessUserResponseBody,
    AdminAccessUsersResponseBody,
    AdminAgentSummaryResponseBody,
    AdminCreditGrantResponseBody,
    AdminGrantCreditsPayload,
    AdminOrganizationDetailResponseBody,
    AdminOrganizationSearchResponseBody,
    AdminOrganizationSummaryResponseBody,
    AdminUpdateOrganizationLimitsPayload,
    AdminUserSummaryResponseBody,
)
from app.dependencies import (
    get_admin_service,
    get_admin_user_id,
    get_db_session,
    get_organization_service,
)

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/access/users", response_model=AdminAccessUsersResponseBody)
async def list_admin_access_users(
    q: str = Query(min_length=2, max_length=200),
    limit: int = Query(default=20, ge=1, le=50),
    access_status: UserAccessStatus | None = Query(default=None),
    _admin_user_id: str = Depends(get_admin_user_id),
    session: AsyncSession = Depends(get_db_session),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminAccessUsersResponseBody:
    """Search bootstrapped users by platform access status."""
    users = await admin_service.search_access_users(
        session,
        query=q,
        access_status=access_status,
        limit=limit,
    )
    return AdminAccessUsersResponseBody(
        users=[
            AdminAccessUserResponseBody.model_validate(user, from_attributes=True)
            for user in users
        ]
    )


@router.post(
    "/access/users/{user_id}/grant",
    response_model=AdminAccessUserResponseBody,
)
async def grant_admin_user_access(
    user_id: str,
    admin_user_id: str = Depends(get_admin_user_id),
    session: AsyncSession = Depends(get_db_session),
    admin_service: AdminService = Depends(get_admin_service),
    organization_service: OrganizationService = Depends(get_organization_service),
) -> AdminAccessUserResponseBody:
    """Grant platform access to one bootstrapped user."""
    try:
        await organization_service.grant_user_access(
            session,
            user_id=user_id,
            granted_by_user_id=admin_user_id,
        )
        user = await admin_service.get_access_user(session, user_id=user_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return AdminAccessUserResponseBody.model_validate(user, from_attributes=True)


@router.post(
    "/access/users/{user_id}/revoke",
    response_model=AdminAccessUserResponseBody,
)
async def revoke_admin_user_access(
    user_id: str,
    _admin_user_id: str = Depends(get_admin_user_id),
    session: AsyncSession = Depends(get_db_session),
    admin_service: AdminService = Depends(get_admin_service),
    organization_service: OrganizationService = Depends(get_organization_service),
) -> AdminAccessUserResponseBody:
    """Revoke platform access from one non-admin user."""
    try:
        await organization_service.revoke_user_access(session, user_id=user_id)
        user = await admin_service.get_access_user(session, user_id=user_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return AdminAccessUserResponseBody.model_validate(user, from_attributes=True)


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
        organizations=[
            AdminOrganizationSummaryResponseBody.model_validate(
                org,
                from_attributes=True,
            )
            for org in organizations
        ]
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
        organization=AdminOrganizationSummaryResponseBody.model_validate(
            detail.organization,
            from_attributes=True,
        ),
        users=[
            AdminUserSummaryResponseBody.model_validate(user, from_attributes=True)
            for user in detail.users
        ],
        agents=[
            AdminAgentSummaryResponseBody.model_validate(agent, from_attributes=True)
            for agent in detail.agents
        ],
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
    return AdminOrganizationSummaryResponseBody.model_validate(
        organization,
        from_attributes=True,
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
