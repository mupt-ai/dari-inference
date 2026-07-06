"""Platform admin routes."""

from __future__ import annotations

from collections.abc import Sequence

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
    AdminRouterSummaryResponseBody,
    AdminUpdateOrganizationLimitsPayload,
    AdminUpdateRouterModelCatalogPayload,
    AdminUpdateRouterRetentionPayload,
    AdminUserSummaryResponseBody,
    RouterModelCatalogResponseBody,
    RouterModelGroupResponseBody,
    RouterModelResponseBody,
)
from agent_host.application.routing_model_catalog import (
    RouterModelCatalogEntry,
    RouterModelCatalogGroup,
    RouterModelCost,
    list_router_model_catalog,
    replace_router_model_catalog,
)
from app.dependencies import (
    get_admin_service,
    get_admin_user_id,
    get_db_session,
)

router = APIRouter(prefix="/admin", tags=["admin"])


def _router_model_catalog_body(
    groups: Sequence[RouterModelCatalogGroup],
) -> RouterModelCatalogResponseBody:
    return RouterModelCatalogResponseBody(
        groups=[
            RouterModelGroupResponseBody(
                provider=group.provider,
                provider_label=group.provider_label,
                supports_managed_key=group.supports_managed_key,
                models=[
                    RouterModelResponseBody.model_validate(model, from_attributes=True)
                    for model in group.models
                ],
            )
            for group in groups
        ]
    )


@router.get("/router-model-catalog", response_model=RouterModelCatalogResponseBody)
async def get_admin_router_model_catalog(
    _admin_user_id: str = Depends(get_admin_user_id),
    session: AsyncSession = Depends(get_db_session),
) -> RouterModelCatalogResponseBody:
    """Return the platform-managed router model catalog."""
    groups = await list_router_model_catalog(session)
    return _router_model_catalog_body(groups)


@router.put("/router-model-catalog", response_model=RouterModelCatalogResponseBody)
async def update_admin_router_model_catalog(
    payload: AdminUpdateRouterModelCatalogPayload,
    _admin_user_id: str = Depends(get_admin_user_id),
    session: AsyncSession = Depends(get_db_session),
) -> RouterModelCatalogResponseBody:
    """Replace the platform-managed router model catalog."""
    try:
        groups = await replace_router_model_catalog(
            session,
            [
                RouterModelCatalogEntry(
                    id=model.id,
                    provider=model.provider,
                    provider_label=model.provider_label,
                    display_name=model.display_name,
                    native_model_id=model.native_model_id,
                    base_url=model.base_url,
                    api=model.api,
                    context_window=model.context_window,
                    supports_managed_key=model.supports_managed_key,
                    cost=RouterModelCost(
                        input=model.cost.input,
                        output=model.cost.output,
                        cached_input=model.cost.cached_input,
                        cache_write=model.cost.cache_write,
                        cached_input_set="cached_input" in model.cost.model_fields_set,
                        cache_write_set="cache_write" in model.cost.model_fields_set,
                    ),
                )
                for model in payload.models
            ],
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _router_model_catalog_body(groups)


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
        routers=[
            AdminRouterSummaryResponseBody.model_validate(router, from_attributes=True)
            for router in detail.routers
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


@router.patch(
    "/organizations/{organization_id}/routers/{router_id}/retention",
    response_model=AdminRouterSummaryResponseBody,
)
async def update_admin_router_retention(
    organization_id: str,
    router_id: str,
    payload: AdminUpdateRouterRetentionPayload,
    _admin_user_id: str = Depends(get_admin_user_id),
    session: AsyncSession = Depends(get_db_session),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminRouterSummaryResponseBody:
    """Update admin-managed retention for one organization router."""
    try:
        router_summary = await admin_service.update_router_retention(
            session,
            organization_id=organization_id,
            router_id=router_id,
            zdr=payload.zdr,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return AdminRouterSummaryResponseBody.model_validate(
        router_summary,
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
