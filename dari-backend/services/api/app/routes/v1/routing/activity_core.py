"""Overview, model, and People & Keys routing activity routes."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    PEOPLE_KEYS_DEFAULT_LIMIT,
    PEOPLE_KEYS_MAX_LIMIT,
    SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
    RoutingActivityPeopleKeysQuery,
    RoutingActivityService,
)
from agent_host.contracts import (
    RoutingActivityFilterOptionsResponseBody,
    RoutingActivityModelsResponseBody,
    RoutingActivityOverviewResponseBody,
    RoutingActivityPeopleKeysResponseBody,
    RoutingActivityPeopleSeriesResponseBody,
    RoutingActivityRoutersResponseBody,
    RoutingActivitySeriesResponseBody,
)
from app.dependencies import (
    OrganizationRouteAuthContext,
    get_db_session,
    get_organization_route_auth_context,
    get_routing_activity_service,
)
from app.routes.v1.routing.activity_common import (
    ActivityQuery,
    activity_error_boundary,
    activity_source_protocols,
    get_activity_query,
)
from app.routes.v1.routing.activity_responses import (
    filter_options_response,
    models_response,
    overview_response,
    people_keys_response,
    people_series_response,
    routers_response,
    series_response,
)

router = APIRouter()


@router.get(
    "/filter-options",
    response_model=RoutingActivityFilterOptionsResponseBody,
)
async def get_routing_activity_filter_options(
    source_scope: Annotated[str | None, Query(max_length=128)] = None,
    query: ActivityQuery = Depends(get_activity_query),
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: RoutingActivityService = Depends(get_routing_activity_service),
) -> RoutingActivityFilterOptionsResponseBody:
    with activity_error_boundary():
        selected_protocols = activity_source_protocols(
            source_scope,
            default=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
        )
        options = await service.filter_options(
            session,
            org.organization_id,
            user_id=org.user_id,
            start=query.start,
            end=query.end,
            source_protocols=selected_protocols,
        )
    return filter_options_response(options)


@router.get("/overview", response_model=RoutingActivityOverviewResponseBody)
async def get_routing_activity_overview(
    bucket_seconds: int = Query(ge=60),
    source_scope: Annotated[str | None, Query(max_length=128)] = None,
    query: ActivityQuery = Depends(get_activity_query),
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: RoutingActivityService = Depends(get_routing_activity_service),
) -> RoutingActivityOverviewResponseBody:
    with activity_error_boundary():
        selected_protocols = activity_source_protocols(
            source_scope,
            default=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
        )
        overview = await service.overview(
            session,
            org.organization_id,
            user_id=org.user_id,
            filters=query.activity_filters(
                bucket_seconds=bucket_seconds,
                source_protocols=selected_protocols,
            ),
        )
    return overview_response(overview)


@router.get("/series", response_model=RoutingActivitySeriesResponseBody)
async def get_routing_activity_series(
    bucket_seconds: int = Query(ge=60),
    source_scope: Annotated[str | None, Query(max_length=128)] = None,
    query: ActivityQuery = Depends(get_activity_query),
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: RoutingActivityService = Depends(get_routing_activity_service),
) -> RoutingActivitySeriesResponseBody:
    with activity_error_boundary():
        selected_protocols = activity_source_protocols(
            source_scope,
            default=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
        )
        activity = await service.series(
            session,
            org.organization_id,
            user_id=org.user_id,
            filters=query.activity_filters(
                bucket_seconds=bucket_seconds,
                source_protocols=selected_protocols,
            ),
        )
    return series_response(activity)


@router.get("/routers", response_model=RoutingActivityRoutersResponseBody)
async def get_routing_activity_routers(
    bucket_seconds: int = Query(ge=60),
    source_scope: Annotated[str | None, Query(max_length=128)] = None,
    query: ActivityQuery = Depends(get_activity_query),
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: RoutingActivityService = Depends(get_routing_activity_service),
) -> RoutingActivityRoutersResponseBody:
    with activity_error_boundary():
        selected_protocols = activity_source_protocols(
            source_scope,
            default=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
        )
        activity = await service.routers(
            session,
            org.organization_id,
            user_id=org.user_id,
            filters=query.activity_filters(
                bucket_seconds=bucket_seconds,
                source_protocols=selected_protocols,
            ),
        )
    return routers_response(activity)


@router.get("/models", response_model=RoutingActivityModelsResponseBody)
async def get_routing_activity_models(
    source_scope: Annotated[str | None, Query(max_length=128)] = None,
    query: ActivityQuery = Depends(get_activity_query),
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: RoutingActivityService = Depends(get_routing_activity_service),
) -> RoutingActivityModelsResponseBody:
    with activity_error_boundary():
        selected_protocols = activity_source_protocols(
            source_scope,
            default=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
        )
        activity = await service.models(
            session,
            org.organization_id,
            user_id=org.user_id,
            filters=query.models_filters(
                source_protocols=selected_protocols,
            ),
        )
    return models_response(activity)


@router.get("/people-keys", response_model=RoutingActivityPeopleKeysResponseBody)
async def get_routing_activity_people_keys(
    search: str = Query(default="", max_length=200),
    identity_scope: Literal["all", "people", "keys"] = Query(default="all"),
    sort_by: Literal[
        "identity",
        "keys",
        "conversations",
        "messages",
        "tokens",
        "spend",
        "last_active",
    ] = Query(default="last_active"),
    sort_direction: Literal["asc", "desc"] = Query(default="desc"),
    limit: int = Query(
        default=PEOPLE_KEYS_DEFAULT_LIMIT,
        ge=1,
        le=PEOPLE_KEYS_MAX_LIMIT,
    ),
    offset: int = Query(default=0, ge=0),
    source_scope: Annotated[str | None, Query(max_length=128)] = None,
    query: ActivityQuery = Depends(get_activity_query),
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: RoutingActivityService = Depends(get_routing_activity_service),
) -> RoutingActivityPeopleKeysResponseBody:
    with activity_error_boundary():
        selected_protocols = activity_source_protocols(
            source_scope,
            default=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
        )
        activity = await service.people_keys(
            session,
            org.organization_id,
            user_id=org.user_id,
            filters=query.models_filters(
                source_protocols=selected_protocols,
            ),
            query=RoutingActivityPeopleKeysQuery(
                search=search,
                identity_scope=identity_scope,
                sort_by=sort_by,
                sort_direction=sort_direction,
                limit=limit,
                offset=offset,
            ),
        )
    return people_keys_response(activity)


@router.get("/people-series", response_model=RoutingActivityPeopleSeriesResponseBody)
async def get_routing_activity_people_series(
    bucket_seconds: int = Query(ge=60),
    comparison_user_id: list[str] | None = Query(default=None),
    source_scope: Annotated[str | None, Query(max_length=128)] = None,
    query: ActivityQuery = Depends(get_activity_query),
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: RoutingActivityService = Depends(get_routing_activity_service),
) -> RoutingActivityPeopleSeriesResponseBody:
    with activity_error_boundary():
        selected_protocols = activity_source_protocols(
            source_scope,
            default=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
        )
        activity = await service.people_series(
            session,
            org.organization_id,
            user_id=org.user_id,
            filters=query.activity_filters(
                bucket_seconds=bucket_seconds,
                source_protocols=selected_protocols,
            ),
            comparison_user_ids=tuple(comparison_user_id or ()),
        )
    return people_series_response(activity)
