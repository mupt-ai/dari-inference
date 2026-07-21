"""Person and API-key aggregates over persisted routing requests."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from .routing_activity_query import ActivityCriteria
from .routing_people_identity import load_identity_page
from .routing_people_series import load_people_chart_series
from .routing_people_types import (
    PEOPLE_COMPARISON_MAX_USERS,
    PEOPLE_KEYS_MAX_LIMIT,
    RoutingActivityPeopleKeys,
    RoutingActivityPeopleKeysQuery,
    RoutingActivityPeopleSeries,
)

IDENTITY_SCOPES = frozenset({"all", "people", "keys"})
IDENTITY_SORTS = frozenset(
    {
        "identity",
        "keys",
        "conversations",
        "messages",
        "tokens",
        "spend",
        "last_active",
    }
)
SORT_DIRECTIONS = frozenset({"asc", "desc"})


async def load_people_keys_activity(
    session: AsyncSession,
    *,
    organization_id: str,
    start: datetime,
    end: datetime,
    criteria: ActivityCriteria,
    query: RoutingActivityPeopleKeysQuery,
) -> RoutingActivityPeopleKeys:
    normalized = _validated_query(query)
    identities, identity_count = await load_identity_page(
        session,
        organization_id=organization_id,
        criteria=criteria,
        query=normalized,
    )
    next_offset = normalized.offset + len(identities)
    return RoutingActivityPeopleKeys(
        start=start,
        end=end,
        identities=identities,
        identity_count=identity_count,
        limit=normalized.limit,
        offset=normalized.offset,
        next_offset=next_offset if next_offset < identity_count else None,
    )


async def load_people_series_activity(
    session: AsyncSession,
    *,
    start: datetime,
    end: datetime,
    bucket_seconds: int,
    criteria: ActivityCriteria,
    comparison_user_ids: tuple[str, ...],
) -> RoutingActivityPeopleSeries:
    requested_user_ids = _validated_comparison_user_ids(comparison_user_ids)
    active_people, comparison_users, people_series = await load_people_chart_series(
        session,
        start=start,
        bucket_seconds=bucket_seconds,
        criteria=criteria,
        requested_user_ids=requested_user_ids,
    )
    return RoutingActivityPeopleSeries(
        start=start,
        end=end,
        bucket_seconds=bucket_seconds,
        active_people_series=active_people,
        comparison_users=comparison_users,
        people_series=people_series,
    )


def _validated_query(
    query: RoutingActivityPeopleKeysQuery,
) -> RoutingActivityPeopleKeysQuery:
    search = query.search.strip()
    if len(search) > 200:
        raise ValueError("People & Keys search cannot exceed 200 characters.")
    if query.identity_scope not in IDENTITY_SCOPES:
        raise ValueError("Unsupported People & Keys identity scope.")
    if query.sort_by not in IDENTITY_SORTS:
        raise ValueError("Unsupported People & Keys sort column.")
    if query.sort_direction not in SORT_DIRECTIONS:
        raise ValueError("Unsupported People & Keys sort direction.")
    if query.limit < 1 or query.limit > PEOPLE_KEYS_MAX_LIMIT:
        raise ValueError(
            f"People & Keys limit must be between 1 and {PEOPLE_KEYS_MAX_LIMIT}."
        )
    if query.offset < 0:
        raise ValueError("People & Keys offset cannot be negative.")
    return RoutingActivityPeopleKeysQuery(
        search=search,
        identity_scope=query.identity_scope,
        sort_by=query.sort_by,
        sort_direction=query.sort_direction,
        limit=query.limit,
        offset=query.offset,
    )


def _validated_comparison_user_ids(user_ids: tuple[str, ...]) -> tuple[str, ...]:
    normalized = tuple(dict.fromkeys(user_ids))
    if len(normalized) > PEOPLE_COMPARISON_MAX_USERS:
        raise ValueError(
            f"Select at most {PEOPLE_COMPARISON_MAX_USERS} people to compare."
        )
    if any(not user_id or len(user_id) > 200 for user_id in normalized):
        raise ValueError("Comparison user IDs must contain 1 to 200 characters.")
    return normalized
