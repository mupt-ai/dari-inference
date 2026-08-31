"""Per-router aggregates for compact routing Activity surfaces."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.db import RoutingRequest

from .query import (
    ActivityCriteria,
    RoutingActivityFilters,
    decimal_text,
    messages_sent_expression,
)
from .savings import load_router_savings_estimates
from .sql import activity_bucket_index


@dataclass(frozen=True, slots=True)
class RoutingActivityRouterSeriesPoint:
    bucket_start: datetime
    messages_sent: int


@dataclass(frozen=True, slots=True)
class RoutingActivityRouterSummary:
    router_id: str
    messages_sent: int
    completed_requests: int
    provider_error_requests: int
    selector_error_requests: int
    aborted_requests: int
    provider_spend_usd: str | None
    savings_vs_most_expensive_usd: str | None
    series: tuple[RoutingActivityRouterSeriesPoint, ...]


@dataclass(frozen=True, slots=True)
class RoutingActivityRouters:
    start: datetime
    end: datetime
    bucket_seconds: int
    routers: tuple[RoutingActivityRouterSummary, ...]


async def load_router_activity(
    session: AsyncSession,
    *,
    filters: RoutingActivityFilters,
    criteria: ActivityCriteria,
) -> RoutingActivityRouters:
    summary_rows = (
        await session.execute(
            select(
                RoutingRequest.router_id,
                _status_count("completed").label("completed_requests"),
                _status_count("provider_error").label("provider_error_requests"),
                _status_count("selector_error").label("selector_error_requests"),
                _status_count("aborted").label("aborted_requests"),
                func.sum(RoutingRequest.provider_total_cost_usd).label(
                    "provider_spend"
                ),
            )
            .where(*criteria, RoutingRequest.router_id.is_not(None))
            .group_by(RoutingRequest.router_id)
            .order_by(RoutingRequest.router_id)
        )
    ).all()
    savings_by_router = await load_router_savings_estimates(
        session,
        criteria=criteria,
    )
    series_by_router = await _load_router_series(
        session,
        filters=filters,
        criteria=criteria,
    )
    routers: list[RoutingActivityRouterSummary] = []
    for row in summary_rows:
        router_id = str(row.router_id)
        series = series_by_router.get(router_id, ())
        routers.append(
            RoutingActivityRouterSummary(
                router_id=router_id,
                messages_sent=sum(point.messages_sent for point in series),
                completed_requests=int(row.completed_requests or 0),
                provider_error_requests=int(row.provider_error_requests or 0),
                selector_error_requests=int(row.selector_error_requests or 0),
                aborted_requests=int(row.aborted_requests or 0),
                provider_spend_usd=decimal_text(row.provider_spend),
                savings_vs_most_expensive_usd=savings_by_router.get(router_id),
                series=series,
            )
        )

    return RoutingActivityRouters(
        start=filters.start,
        end=filters.end,
        bucket_seconds=filters.bucket_seconds,
        routers=tuple(routers),
    )


def _status_count(status: str):
    return func.coalesce(
        func.sum(case((RoutingRequest.status == status, 1), else_=0)),
        0,
    )


async def _load_router_series(
    session: AsyncSession,
    *,
    filters: RoutingActivityFilters,
    criteria: ActivityCriteria,
) -> dict[str, tuple[RoutingActivityRouterSeriesPoint, ...]]:
    bucket_index = activity_bucket_index(
        session,
        filters.start,
        filters.bucket_seconds,
    )
    rows = (
        await session.execute(
            select(
                RoutingRequest.router_id,
                bucket_index.label("bucket_index"),
                messages_sent_expression().label("messages_sent"),
            )
            .where(*criteria, RoutingRequest.router_id.is_not(None))
            .group_by(RoutingRequest.router_id, bucket_index)
            .order_by(RoutingRequest.router_id, bucket_index)
        )
    ).all()
    grouped: dict[str, list[RoutingActivityRouterSeriesPoint]] = {}
    for row in rows:
        router_id = str(row.router_id)
        grouped.setdefault(router_id, []).append(
            RoutingActivityRouterSeriesPoint(
                bucket_start=filters.start
                + timedelta(
                    seconds=int(row.bucket_index) * filters.bucket_seconds,
                ),
                messages_sent=int(row.messages_sent or 0),
            )
        )
    return {router_id: tuple(points) for router_id, points in grouped.items()}
