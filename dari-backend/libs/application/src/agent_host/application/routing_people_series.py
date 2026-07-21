"""Bounded chart-series queries for People & Keys activity."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.db import RoutingRequest, User

from .routing_activity_query import (
    ActivityCriteria,
    decimal_text,
    messages_sent_expression,
    sum_expression,
)
from .routing_activity_sql import activity_bucket_index
from .routing_people_types import (
    PEOPLE_COMPARISON_MAX_USERS,
    RoutingActivityActivePeoplePoint,
    RoutingActivityComparisonUser,
    RoutingActivityPersonSeriesPoint,
)

DEFAULT_COMPARISON_USERS = 3


async def load_people_chart_series(
    session: AsyncSession,
    *,
    start: datetime,
    bucket_seconds: int,
    criteria: ActivityCriteria,
    requested_user_ids: tuple[str, ...],
) -> tuple[
    tuple[RoutingActivityActivePeoplePoint, ...],
    tuple[RoutingActivityComparisonUser, ...],
    tuple[RoutingActivityPersonSeriesPoint, ...],
]:
    active_people = await _load_active_people_series(
        session,
        start=start,
        bucket_seconds=bucket_seconds,
        criteria=criteria,
    )
    user_ids = requested_user_ids or await _default_comparison_user_ids(
        session,
        criteria,
    )
    users = await _load_comparison_users(session, user_ids)
    series = await _load_people_series(
        session,
        start=start,
        bucket_seconds=bucket_seconds,
        criteria=criteria,
        user_ids=tuple(user.id for user in users),
    )
    return active_people, users, series


async def _load_active_people_series(
    session: AsyncSession,
    *,
    start: datetime,
    bucket_seconds: int,
    criteria: ActivityCriteria,
) -> tuple[RoutingActivityActivePeoplePoint, ...]:
    bucket_index = activity_bucket_index(session, start, bucket_seconds)
    rows = (
        await session.execute(
            select(
                bucket_index.label("bucket_index"),
                func.count(func.distinct(RoutingRequest.attributed_user_id)).label(
                    "active_people"
                ),
            )
            .where(*criteria, RoutingRequest.attributed_user_id.is_not(None))
            .group_by(bucket_index)
            .order_by(bucket_index)
        )
    ).all()
    return tuple(
        RoutingActivityActivePeoplePoint(
            bucket_start=start
            + timedelta(seconds=int(row.bucket_index) * bucket_seconds),
            active_people=int(row.active_people or 0),
        )
        for row in rows
    )


async def _default_comparison_user_ids(
    session: AsyncSession,
    criteria: ActivityCriteria,
) -> tuple[str, ...]:
    rows = (
        await session.execute(
            select(
                RoutingRequest.attributed_user_id,
                func.count(RoutingRequest.id).label("model_steps"),
            )
            .where(*criteria, RoutingRequest.attributed_user_id.is_not(None))
            .group_by(RoutingRequest.attributed_user_id)
            .order_by(
                func.count(RoutingRequest.id).desc(),
                RoutingRequest.attributed_user_id,
            )
            .limit(DEFAULT_COMPARISON_USERS)
        )
    ).all()
    return tuple(str(row.attributed_user_id) for row in rows)


async def _load_comparison_users(
    session: AsyncSession,
    user_ids: tuple[str, ...],
) -> tuple[RoutingActivityComparisonUser, ...]:
    if not user_ids:
        return ()
    unique_ids = tuple(dict.fromkeys(user_ids))[:PEOPLE_COMPARISON_MAX_USERS]
    users = (
        await session.execute(select(User).where(User.id.in_(unique_ids)))
    ).scalars()
    by_id = {user.id: user for user in users}
    return tuple(
        RoutingActivityComparisonUser(
            id=user_id,
            name=by_id[user_id].display_name or by_id[user_id].email,
            email=by_id[user_id].email,
        )
        for user_id in unique_ids
        if user_id in by_id
    )


async def _load_people_series(
    session: AsyncSession,
    *,
    start: datetime,
    bucket_seconds: int,
    criteria: ActivityCriteria,
    user_ids: tuple[str, ...],
) -> tuple[RoutingActivityPersonSeriesPoint, ...]:
    if not user_ids:
        return ()
    bucket_index = activity_bucket_index(session, start, bucket_seconds)
    rows = (
        await session.execute(
            select(
                bucket_index.label("bucket_index"),
                RoutingRequest.attributed_user_id,
                messages_sent_expression().label("messages_sent"),
                func.count(RoutingRequest.id).label("model_steps"),
                sum_expression(RoutingRequest.provider_total_tokens).label(
                    "total_tokens"
                ),
                func.sum(RoutingRequest.provider_total_cost_usd).label(
                    "provider_spend"
                ),
            )
            .where(*criteria, RoutingRequest.attributed_user_id.in_(user_ids))
            .group_by(bucket_index, RoutingRequest.attributed_user_id)
            .order_by(bucket_index, RoutingRequest.attributed_user_id)
        )
    ).all()
    conversation_counts = await _people_bucket_conversation_counts(
        session,
        start=start,
        bucket_seconds=bucket_seconds,
        criteria=criteria,
        user_ids=user_ids,
    )
    return tuple(
        RoutingActivityPersonSeriesPoint(
            bucket_start=start
            + timedelta(seconds=int(row.bucket_index) * bucket_seconds),
            user_id=str(row.attributed_user_id),
            messages_sent=int(row.messages_sent or 0),
            model_steps=int(row.model_steps or 0),
            conversations=conversation_counts.get(
                (int(row.bucket_index), str(row.attributed_user_id)),
                0,
            ),
            provider_total_tokens=int(row.total_tokens or 0),
            provider_spend_usd=decimal_text(row.provider_spend),
        )
        for row in rows
    )


async def _people_bucket_conversation_counts(
    session: AsyncSession,
    *,
    start: datetime,
    bucket_seconds: int,
    criteria: ActivityCriteria,
    user_ids: tuple[str, ...],
) -> dict[tuple[int, str], int]:
    bucket_index = activity_bucket_index(session, start, bucket_seconds)
    conversation_marker = func.coalesce(
        func.nullif(RoutingRequest.conversation_id, ""),
        RoutingRequest.request_id,
    )
    distinct_conversations = (
        select(
            bucket_index.label("bucket_index"),
            RoutingRequest.attributed_user_id.label("attributed_user_id"),
            RoutingRequest.router_id,
            RoutingRequest.api_key_id,
            conversation_marker.label("conversation_marker"),
        )
        .where(*criteria, RoutingRequest.attributed_user_id.in_(user_ids))
        .distinct()
        .subquery()
    )
    rows = (
        await session.execute(
            select(
                distinct_conversations.c.bucket_index,
                distinct_conversations.c.attributed_user_id,
                func.count().label("conversations"),
            ).group_by(
                distinct_conversations.c.bucket_index,
                distinct_conversations.c.attributed_user_id,
            )
        )
    ).all()
    return {
        (int(row.bucket_index), str(row.attributed_user_id)): int(
            row.conversations or 0
        )
        for row in rows
    }
