"""Organization-scoped routing activity read service."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from ..organizations import _require_admin_membership
from .overview import (
    RoutingActivityOverview,
    RoutingActivitySeries,
    load_activity_overview,
    load_activity_series,
)
from .query import (
    RoutingActivityFilterOptions,
    RoutingActivityFilters,
    RoutingActivityModelsFilters,
    RoutingActivitySourceProtocols,
    base_criteria,
    dimension_criteria,
    load_filter_options,
    validated_filters,
    validated_models_filters,
)
from .routers import RoutingActivityRouters, load_router_activity
from .models import (
    RoutingActivityModels,
    load_models_activity,
)
from .people import (
    load_people_keys_activity,
    load_people_series_activity,
)
from .people_types import (
    RoutingActivityPeopleKeys,
    RoutingActivityPeopleKeysQuery,
    RoutingActivityPeopleSeries,
)
from .tool_skill_activity import (
    load_tool_skill_activity,
    load_tool_skill_detail,
    load_tool_skill_inventory,
)
from .tool_skill_types import (
    MAX_SELECTED_SERIES,
    TOOL_SKILL_INVENTORY_MAX_LIMIT,
    RoutingToolSkillActivity,
    RoutingToolSkillDetail,
    RoutingToolSkillInventoryPage,
    RoutingToolSkillInventoryQuery,
    ToolSkillMode,
    ToolSkillSeriesMetric,
)
from .tool_exchange_types import (
    RoutingToolExchangePage,
    RoutingToolExchangeQuery,
)
from .tool_exchanges import load_tool_exchanges


class RoutingActivityService:
    """Read organization-scoped routing activity."""

    async def filter_options(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
        start: datetime,
        end: datetime,
        source_protocols: RoutingActivitySourceProtocols,
    ) -> RoutingActivityFilterOptions:
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        normalized = validated_models_filters(
            RoutingActivityModelsFilters(
                start=start,
                end=end,
                source_protocols=source_protocols,
            )
        )
        return await load_filter_options(
            session,
            organization_id,
            base_criteria(organization_id, normalized),
        )

    async def overview(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
        filters: RoutingActivityFilters,
    ) -> RoutingActivityOverview:
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        normalized = validated_filters(filters)
        criteria = [
            *base_criteria(organization_id, normalized),
            *dimension_criteria(normalized),
        ]
        return await load_activity_overview(
            session,
            filters=normalized,
            criteria=criteria,
        )

    async def series(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
        filters: RoutingActivityFilters,
    ) -> RoutingActivitySeries:
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        normalized = validated_filters(filters)
        return await load_activity_series(
            session,
            filters=normalized,
            criteria=[
                *base_criteria(organization_id, normalized),
                *dimension_criteria(normalized),
            ],
        )

    async def models(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
        filters: RoutingActivityModelsFilters,
    ) -> RoutingActivityModels:
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        normalized = validated_models_filters(filters)
        unfiltered = base_criteria(organization_id, normalized)
        filtered = [*unfiltered, *dimension_criteria(normalized)]
        return await load_models_activity(
            session,
            filters=normalized,
            base_criteria=unfiltered,
            filtered_criteria=filtered,
        )

    async def routers(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
        filters: RoutingActivityFilters,
    ) -> RoutingActivityRouters:
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        normalized = validated_filters(filters)
        return await load_router_activity(
            session,
            filters=normalized,
            criteria=[
                *base_criteria(organization_id, normalized),
                *dimension_criteria(normalized),
            ],
        )

    async def people_keys(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
        filters: RoutingActivityModelsFilters,
        query: RoutingActivityPeopleKeysQuery | None = None,
    ) -> RoutingActivityPeopleKeys:
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        normalized = validated_models_filters(filters)
        criteria = [
            *base_criteria(organization_id, normalized),
            *dimension_criteria(normalized),
        ]
        return await load_people_keys_activity(
            session,
            organization_id=organization_id,
            start=normalized.start,
            end=normalized.end,
            criteria=criteria,
            query=query or RoutingActivityPeopleKeysQuery(),
        )

    async def people_series(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
        filters: RoutingActivityFilters,
        comparison_user_ids: tuple[str, ...] = (),
    ) -> RoutingActivityPeopleSeries:
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        normalized = validated_filters(filters)
        return await load_people_series_activity(
            session,
            start=normalized.start,
            end=normalized.end,
            bucket_seconds=normalized.bucket_seconds,
            criteria=[
                *base_criteria(organization_id, normalized),
                *dimension_criteria(normalized),
            ],
            comparison_user_ids=comparison_user_ids,
        )

    async def tool_skills(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
        filters: RoutingActivityFilters,
        mode: ToolSkillMode,
        series_metric: ToolSkillSeriesMetric = "uses",
        series_ids: tuple[str, ...] = (),
    ) -> RoutingToolSkillActivity:
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        normalized = validated_filters(filters)
        return await load_tool_skill_activity(
            session,
            organization_id=organization_id,
            start=normalized.start,
            end=normalized.end,
            bucket_seconds=normalized.bucket_seconds,
            mode=mode,
            series_metric=_validated_series_metric(mode, series_metric),
            criteria=[
                *base_criteria(organization_id, normalized),
                *dimension_criteria(normalized),
            ],
            series_ids=_validated_series_ids(series_ids),
        )

    async def tool_skill_detail(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
        filters: RoutingActivityFilters,
        mode: ToolSkillMode,
        capability_id: str,
    ) -> RoutingToolSkillDetail | None:
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        normalized = validated_filters(filters)
        if not capability_id or len(capability_id) > 512:
            raise ValueError("Tool or skill identity must contain 1 to 512 characters.")
        return await load_tool_skill_detail(
            session,
            organization_id=organization_id,
            start=normalized.start,
            end=normalized.end,
            bucket_seconds=normalized.bucket_seconds,
            mode=mode,
            capability_id=capability_id,
            criteria=[
                *base_criteria(organization_id, normalized),
                *dimension_criteria(normalized),
            ],
        )

    async def tool_skill_inventory(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
        filters: RoutingActivityModelsFilters,
        mode: ToolSkillMode,
        query: RoutingToolSkillInventoryQuery,
    ) -> RoutingToolSkillInventoryPage:
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        normalized = validated_models_filters(filters)
        return await load_tool_skill_inventory(
            session,
            organization_id=organization_id,
            mode=mode,
            criteria=[
                *base_criteria(organization_id, normalized),
                *dimension_criteria(normalized),
            ],
            query=_validated_inventory_query(query),
        )

    async def tool_exchanges(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
        filters: RoutingActivityModelsFilters,
        query: RoutingToolExchangeQuery,
    ) -> RoutingToolExchangePage:
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        return await load_tool_exchanges(
            session,
            organization_id=organization_id,
            filters=validated_models_filters(filters),
            query=query,
        )


def _validated_series_ids(series_ids: tuple[str, ...]) -> tuple[str, ...]:
    normalized = tuple(dict.fromkeys(series_ids))
    if len(normalized) > MAX_SELECTED_SERIES:
        raise ValueError(f"Select at most {MAX_SELECTED_SERIES} tool or skill series.")
    if any(not series_id or len(series_id) > 512 for series_id in normalized):
        raise ValueError("Tool or skill series IDs must contain 1 to 512 characters.")
    return normalized


def _validated_series_metric(
    mode: ToolSkillMode,
    metric: ToolSkillSeriesMetric,
) -> ToolSkillSeriesMetric:
    if mode == "tools" and metric != "uses":
        raise ValueError("Tool series can only be ranked by uses.")
    return metric


def _validated_inventory_query(
    query: RoutingToolSkillInventoryQuery,
) -> RoutingToolSkillInventoryQuery:
    search = query.search.strip()
    if len(search) > 200:
        raise ValueError("Tool or skill search must be at most 200 characters.")
    if query.sort_by not in {"name", "uses", "file_reads", "latest"}:
        raise ValueError("Unsupported tool or skill sort column.")
    if query.sort_direction not in {"asc", "desc"}:
        raise ValueError("Unsupported tool or skill sort direction.")
    if not 1 <= query.limit <= TOOL_SKILL_INVENTORY_MAX_LIMIT:
        raise ValueError(
            "Tool or skill page limit must be between "
            f"1 and {TOOL_SKILL_INVENTORY_MAX_LIMIT}."
        )
    if query.offset < 0:
        raise ValueError("Tool or skill page offset must be non-negative.")
    return RoutingToolSkillInventoryQuery(
        search=search,
        sort_by=query.sort_by,
        sort_direction=query.sort_direction,
        limit=query.limit,
        offset=query.offset,
    )
