"""Platform admin routes."""

from __future__ import annotations

from threading import Lock

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    AdminService,
    BillingService,
    ExperimentalRouterService,
    PublicBenchmarkEvalService,
    UserErasureService,
)
from agent_host.contracts import (
    AdminPublicBenchmarkSyncResponseBody,
    AdminPublicBenchmarkSyncResultResponseBody,
    AdminCreditGrantResponseBody,
    AdminEraseUserPayload,
    AdminEraseUserResponseBody,
    AdminGrantCreditsPayload,
    AdminOrganizationDetailResponseBody,
    AdminOrganizationSearchResponseBody,
    AdminOrganizationSummaryResponseBody,
    AdminRouterSummaryResponseBody,
    AdminUpdateComplimentaryProPayload,
    AdminUpdateRouterRetentionPayload,
    AdminUserSummaryResponseBody,
)
from app.dependencies import (
    get_admin_service,
    get_admin_user_id,
    get_billing_service,
    get_db_session,
    get_experimental_router_service,
    get_user_erasure_service,
)

router = APIRouter(prefix="/admin", tags=["admin"])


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
        routers=[
            AdminRouterSummaryResponseBody.model_validate(router, from_attributes=True)
            for router in detail.routers
        ],
    )


@router.patch(
    "/organizations/{organization_id}/complimentary-pro",
    response_model=AdminOrganizationSummaryResponseBody,
)
async def update_admin_complimentary_pro(
    organization_id: str,
    payload: AdminUpdateComplimentaryProPayload,
    _admin_user_id: str = Depends(get_admin_user_id),
    session: AsyncSession = Depends(get_db_session),
    admin_service: AdminService = Depends(get_admin_service),
    billing_service: BillingService = Depends(get_billing_service),
) -> AdminOrganizationSummaryResponseBody:
    """Grant or revoke complimentary Pro for one organization."""
    try:
        if payload.enabled:
            await billing_service.grant_complimentary_pro(
                session, organization_id=organization_id
            )
        else:
            await billing_service.revoke_complimentary_pro(
                session, organization_id=organization_id
            )
        summary = await admin_service.organization_summary(
            session, organization_id=organization_id
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return AdminOrganizationSummaryResponseBody.model_validate(
        summary,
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


@router.post("/users/{user_id}/erase", response_model=AdminEraseUserResponseBody)
async def erase_admin_user(
    user_id: str,
    payload: AdminEraseUserPayload,
    _admin_user_id: str = Depends(get_admin_user_id),
    session: AsyncSession = Depends(get_db_session),
    erasure_service: UserErasureService = Depends(get_user_erasure_service),
) -> AdminEraseUserResponseBody:
    """Erase one user's personal data and the organizations only they belong to."""
    try:
        result = await erasure_service.erase_user(
            session, user_id=user_id, confirm_email=payload.confirm_email
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return AdminEraseUserResponseBody.model_validate(result, from_attributes=True)


@router.delete("/experimental-routers/{flag}", status_code=204)
async def unpublish_experimental_router(
    flag: str,
    _admin_user_id: str = Depends(get_admin_user_id),
    session: AsyncSession = Depends(get_db_session),
    service: ExperimentalRouterService = Depends(get_experimental_router_service),
) -> None:
    """Take down any organization's flag. Routers set up from it keep
    working."""
    try:
        await service.unpublish(session, flag=flag, organization_id=None)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


_public_benchmark_sync_gate = Lock()


@router.post(
    "/public-benchmarks/sync",
    response_model=AdminPublicBenchmarkSyncResponseBody,
)
async def run_admin_public_benchmark_sync(
    _admin_user_id: str = Depends(get_admin_user_id),
    session: AsyncSession = Depends(get_db_session),
) -> AdminPublicBenchmarkSyncResponseBody:
    """Run the public benchmark sync in-process."""
    if not _public_benchmark_sync_gate.acquire(blocking=False):
        raise HTTPException(
            status_code=409, detail="A public benchmark sync is already running."
        )
    try:
        results = await PublicBenchmarkEvalService().sync_all(session, strict=True)
    finally:
        _public_benchmark_sync_gate.release()
    return AdminPublicBenchmarkSyncResponseBody(
        results=[
            AdminPublicBenchmarkSyncResultResponseBody(
                eval_id=result.eval_id,
                score_count=result.score_count,
                inactive_score_count=result.inactive_score_count,
                skipped=result.skipped,
                error=result.error,
                unmapped_labels=list(result.unmapped_labels),
                dropped_labels=list(result.dropped_labels),
            )
            for result in results
        ]
    )
