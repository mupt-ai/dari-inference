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
    RoutingActivitySourceScope,
    base_criteria,
    dimension_criteria,
    load_filter_options,
    organization_time_criteria,
    source_scope_criteria,
    validated_filters,
    validated_models_filters,
)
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
)
from .tool_skill_types import (
    MAX_SELECTED_SERIES,
    RoutingToolSkillActivity,
    RoutingToolSkillDetail,
    ToolSkillMode,
)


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
        source_scope: RoutingActivitySourceScope = "openai_chat",
    ) -> RoutingActivityFilterOptions:
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        normalized = validated_models_filters(
            RoutingActivityModelsFilters(start=start, end=end)
        )
        return await load_filter_options(
            session,
            organization_id,
            source_scope_criteria(organization_id, normalized, source_scope),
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
            *source_scope_criteria(organization_id, normalized, "all"),
            *dimension_criteria(normalized),
        ]
        return await load_activity_overview(
            session,
            filters=normalized,
            criteria=criteria,
            organization_id=organization_id,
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
            organization_id=organization_id,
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
            criteria=[
                *organization_time_criteria(organization_id, normalized),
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
                *organization_time_criteria(organization_id, normalized),
                *dimension_criteria(normalized),
            ],
        )


def _validated_series_ids(series_ids: tuple[str, ...]) -> tuple[str, ...]:
    normalized = tuple(dict.fromkeys(series_ids))
    if len(normalized) > MAX_SELECTED_SERIES:
        raise ValueError(f"Select at most {MAX_SELECTED_SERIES} tool or skill series.")
    if any(not series_id or len(series_id) > 512 for series_id in normalized):
        raise ValueError("Tool or skill series IDs must contain 1 to 512 characters.")
    return normalized
