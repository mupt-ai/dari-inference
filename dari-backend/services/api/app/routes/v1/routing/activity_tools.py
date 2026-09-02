"""Tool and skill routing activity routes."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
    TOOL_SKILL_INVENTORY_DEFAULT_LIMIT,
    TOOL_SKILL_INVENTORY_MAX_LIMIT,
    TOOL_EXCHANGE_DEFAULT_LIMIT,
    TOOL_EXCHANGE_MAX_LIMIT,
    TOOL_EXCHANGE_MAX_REQUEST_IDS,
    RoutingActivityService,
    RoutingToolExchangeQuery,
    RoutingToolSkillInventoryQuery,
    ToolExchangeState,
)
from agent_host.contracts import (
    RoutingToolExchangesResponseBody,
    RoutingToolSkillActivityResponseBody,
    RoutingToolSkillDetailResponseBody,
    RoutingToolSkillInventoryResponseBody,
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
from app.routes.v1.routing.activity_tool_responses import (
    tool_exchanges_response,
    tool_skill_activity_response,
    tool_skill_detail_response,
    tool_skill_inventory_response,
)

router = APIRouter()


@router.get(
    "/tool-exchanges",
    response_model=RoutingToolExchangesResponseBody,
)
async def get_routing_tool_exchanges(
    source_scope: Annotated[str | None, Query(max_length=128)] = None,
    exchange_state: list[ToolExchangeState] | None = Query(default=None),
    capability_id: Annotated[str | None, Query(max_length=512)] = None,
    request_id: list[str] | None = Query(default=None),
    include_total: bool = True,
    limit: int = Query(
        default=TOOL_EXCHANGE_DEFAULT_LIMIT,
        ge=1,
        le=TOOL_EXCHANGE_MAX_LIMIT,
    ),
    offset: int = Query(default=0, ge=0),
    query: ActivityQuery = Depends(get_activity_query),
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: RoutingActivityService = Depends(get_routing_activity_service),
) -> RoutingToolExchangesResponseBody:
    with activity_error_boundary():
        selected_protocols = activity_source_protocols(
            source_scope,
            default=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
        )
        request_ids = tuple(request_id or ())
        if len(request_ids) > TOOL_EXCHANGE_MAX_REQUEST_IDS:
            raise ValueError(
                f"Select at most {TOOL_EXCHANGE_MAX_REQUEST_IDS} routing request IDs."
            )
        exchange_query = RoutingToolExchangeQuery(
            states=(
                tuple(exchange_state)
                if exchange_state is not None
                else (
                    ("matched", "unmatched_call")
                    if capability_id is not None
                    else ("matched", "unmatched_call", "orphan_result")
                )
            ),
            capability_id=capability_id,
            request_ids=request_ids,
            include_total=include_total,
            limit=limit,
            offset=offset,
        )
        page = await service.tool_exchanges(
            session,
            org.organization_id,
            user_id=org.user_id,
            filters=query.models_filters(source_protocols=selected_protocols),
            query=exchange_query,
        )
    return tool_exchanges_response(page)


@router.get("/tools-skills", response_model=RoutingToolSkillActivityResponseBody)
async def get_routing_tool_skill_activity(
    mode: Literal["tools", "skills"],
    bucket_seconds: int = Query(ge=60),
    source_scope: Annotated[str | None, Query(max_length=128)] = None,
    series_metric: Literal["uses", "file_reads", "activity"] = "uses",
    series_id: list[str] | None = Query(default=None),
    query: ActivityQuery = Depends(get_activity_query),
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: RoutingActivityService = Depends(get_routing_activity_service),
) -> RoutingToolSkillActivityResponseBody:
    with activity_error_boundary():
        selected_protocols = activity_source_protocols(
            source_scope,
            default=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
        )
        activity = await service.tool_skills(
            session,
            org.organization_id,
            user_id=org.user_id,
            filters=query.activity_filters(
                bucket_seconds=bucket_seconds,
                source_protocols=selected_protocols,
            ),
            mode=mode,
            series_metric=series_metric,
            series_ids=tuple(series_id or ()),
        )
    return tool_skill_activity_response(activity)


@router.get(
    "/tools-skills/inventory",
    response_model=RoutingToolSkillInventoryResponseBody,
)
async def get_routing_tool_skill_inventory(
    mode: Literal["tools", "skills"],
    source_scope: Annotated[str | None, Query(max_length=128)] = None,
    search: Annotated[str, Query(max_length=200)] = "",
    sort_by: Literal["name", "uses", "file_reads", "latest"] = "uses",
    sort_direction: Literal["asc", "desc"] = "desc",
    limit: int = Query(
        default=TOOL_SKILL_INVENTORY_DEFAULT_LIMIT,
        ge=1,
        le=TOOL_SKILL_INVENTORY_MAX_LIMIT,
    ),
    offset: int = Query(default=0, ge=0),
    query: ActivityQuery = Depends(get_activity_query),
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: RoutingActivityService = Depends(get_routing_activity_service),
) -> RoutingToolSkillInventoryResponseBody:
    with activity_error_boundary():
        selected_protocols = activity_source_protocols(
            source_scope,
            default=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
        )
        page = await service.tool_skill_inventory(
            session,
            org.organization_id,
            user_id=org.user_id,
            filters=query.models_filters(source_protocols=selected_protocols),
            mode=mode,
            query=RoutingToolSkillInventoryQuery(
                search=search,
                sort_by=sort_by,
                sort_direction=sort_direction,
                limit=limit,
                offset=offset,
            ),
        )
    return tool_skill_inventory_response(page)


@router.get(
    "/tools-skills/detail",
    response_model=RoutingToolSkillDetailResponseBody,
)
async def get_routing_tool_skill_detail(
    mode: Literal["tools", "skills"],
    capability_id: str = Query(min_length=1, max_length=512),
    bucket_seconds: int = Query(ge=60),
    source_scope: Annotated[str | None, Query(max_length=128)] = None,
    query: ActivityQuery = Depends(get_activity_query),
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: RoutingActivityService = Depends(get_routing_activity_service),
) -> RoutingToolSkillDetailResponseBody:
    with activity_error_boundary():
        selected_protocols = activity_source_protocols(
            source_scope,
            default=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
        )
        detail = await service.tool_skill_detail(
            session,
            org.organization_id,
            user_id=org.user_id,
            filters=query.activity_filters(
                bucket_seconds=bucket_seconds,
                source_protocols=selected_protocols,
            ),
            mode=mode,
            capability_id=capability_id,
        )
    if detail is None:
        raise HTTPException(status_code=404, detail="Tool or skill activity not found.")
    return tool_skill_detail_response(detail)
