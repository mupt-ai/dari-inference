"""Organization-wide routing activity endpoints."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    OrganizationAccessError,
    OrganizationNotFoundError,
    OrganizationPermissionError,
    RoutingActivityFilters,
    RoutingActivityOverview,
    RoutingActivityService,
)
from agent_host.contracts import (
    RoutingActivityApiKeyOptionResponseBody,
    RoutingActivityFilterOptionsResponseBody,
    RoutingActivityModelMixResponseBody,
    RoutingActivityModelOptionResponseBody,
    RoutingActivityOverviewResponseBody,
    RoutingActivityRouterOptionResponseBody,
    RoutingActivitySeriesPointResponseBody,
    RoutingActivitySummaryResponseBody,
    RoutingActivityTopApiKeyResponseBody,
    RoutingActivityUserOptionResponseBody,
    RoutingRequestStatus,
)
from app.dependencies import (
    OrganizationRouteAuthContext,
    get_db_session,
    get_organization_route_auth_context,
    get_routing_activity_service,
)

router = APIRouter(
    prefix="/organizations/{organization_id}/routing/activity",
    tags=["routing"],
)


@router.get("/overview", response_model=RoutingActivityOverviewResponseBody)
async def get_routing_activity_overview(
    from_at: datetime = Query(alias="from"),
    to_at: datetime = Query(alias="to"),
    bucket_seconds: int = Query(ge=60),
    router_id: str | None = Query(default=None),
    api_key_id: list[str] | None = Query(default=None),
    user_id: list[str] | None = Query(default=None),
    model: list[str] | None = Query(default=None),
    provider: str | None = Query(default=None),
    request_status: RoutingRequestStatus | None = Query(
        default=None,
        alias="status",
    ),
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: RoutingActivityService = Depends(get_routing_activity_service),
) -> RoutingActivityOverviewResponseBody:
    try:
        overview = await service.overview(
            session,
            org.organization_id,
            user_id=org.user_id,
            filters=RoutingActivityFilters(
                start=from_at,
                end=to_at,
                bucket_seconds=bucket_seconds,
                router_id=router_id,
                api_key_ids=tuple(api_key_id or ()),
                user_ids=tuple(user_id or ()),
                models=tuple(model or ()),
                provider=provider,
                status=request_status,
            ),
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _overview_response(overview)


def _overview_response(
    overview: RoutingActivityOverview,
) -> RoutingActivityOverviewResponseBody:
    options = overview.filter_options
    return RoutingActivityOverviewResponseBody(
        from_at=overview.start,
        to_at=overview.end,
        bucket_seconds=overview.bucket_seconds,
        summary=RoutingActivitySummaryResponseBody.model_validate(
            overview.summary,
            from_attributes=True,
        ),
        series=[
            RoutingActivitySeriesPointResponseBody.model_validate(
                point,
                from_attributes=True,
            )
            for point in overview.series
        ],
        model_mix=[
            RoutingActivityModelMixResponseBody.model_validate(
                model_mix,
                from_attributes=True,
            )
            for model_mix in overview.model_mix
        ],
        top_api_keys=[
            RoutingActivityTopApiKeyResponseBody.model_validate(
                api_key,
                from_attributes=True,
            )
            for api_key in overview.top_api_keys
        ],
        filter_options=RoutingActivityFilterOptionsResponseBody(
            routers=[
                RoutingActivityRouterOptionResponseBody.model_validate(
                    item,
                    from_attributes=True,
                )
                for item in options.routers
            ],
            api_keys=[
                RoutingActivityApiKeyOptionResponseBody.model_validate(
                    item,
                    from_attributes=True,
                )
                for item in options.api_keys
            ],
            users=[
                RoutingActivityUserOptionResponseBody.model_validate(
                    item,
                    from_attributes=True,
                )
                for item in options.users
            ],
            models=[
                RoutingActivityModelOptionResponseBody.model_validate(
                    item,
                    from_attributes=True,
                )
                for item in options.models
            ],
            providers=list(options.providers),
        ),
    )
