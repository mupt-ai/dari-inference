"""Forward-looking savings aggregates for routing activity.

The routing runtime computes each completed request's sticky-benchmark cost
while it still has the synchronized conversation prefix state. Activity reads
only aggregate those persisted per-request costs against observed provider
spend; they never reconstruct conversation history.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.db import RoutingRequest

from .query import ActivityCriteria


@dataclass(frozen=True, slots=True)
class RoutingActivitySavings:
    by_model: dict[tuple[str, str], str]
    total: str | None


async def load_savings_estimates(
    session: AsyncSession,
    *,
    criteria: ActivityCriteria,
) -> RoutingActivitySavings:
    """Sum persisted benchmark cost minus provider spend within the filters."""
    rows = (
        await session.execute(
            select(
                RoutingRequest.selected_model.label("model"),
                RoutingRequest.selected_provider.label("provider"),
                *_savings_aggregate_columns(),
            )
            .where(*_savings_criteria(criteria))
            .group_by(
                RoutingRequest.selected_model,
                RoutingRequest.selected_provider,
            )
        )
    ).all()

    savings_by_model: dict[tuple[str, str], str] = {}
    complete = bool(rows)
    for row in rows:
        savings = _complete_savings_estimate(
            priced_rows=row.priced_rows,
            estimated_rows=row.estimated_rows,
            benchmark_total=row.benchmark_total,
            provider_total=row.provider_total,
        )
        if savings is None:
            complete = False
            continue
        savings_by_model[(str(row.model), str(row.provider))] = savings

    return RoutingActivitySavings(
        by_model=savings_by_model,
        total=(
            str(sum(map(Decimal, savings_by_model.values()), start=Decimal("0")))
            if complete
            else None
        ),
    )


async def load_router_savings_estimates(
    session: AsyncSession,
    *,
    criteria: ActivityCriteria,
) -> dict[str, str | None]:
    """Return complete persisted savings estimates grouped by router."""
    rows = (
        await session.execute(
            select(
                RoutingRequest.router_id,
                *_savings_aggregate_columns(),
            )
            .where(*_savings_criteria(criteria), RoutingRequest.router_id.is_not(None))
            .group_by(RoutingRequest.router_id)
        )
    ).all()
    return {
        str(row.router_id): _complete_savings_estimate(
            priced_rows=row.priced_rows,
            estimated_rows=row.estimated_rows,
            benchmark_total=row.benchmark_total,
            provider_total=row.provider_total,
        )
        for row in rows
    }


def _savings_aggregate_columns():
    return (
        func.count(RoutingRequest.id).label("priced_rows"),
        func.count(RoutingRequest.benchmark_replay_cost_usd).label("estimated_rows"),
        func.sum(RoutingRequest.benchmark_replay_cost_usd).label("benchmark_total"),
        func.sum(RoutingRequest.provider_total_cost_usd).label("provider_total"),
    )


def _savings_criteria(criteria: ActivityCriteria):
    return (
        *criteria,
        RoutingRequest.selected_model.is_not(None),
        RoutingRequest.selected_provider.is_not(None),
        RoutingRequest.provider_pricing_known.is_(True),
        RoutingRequest.provider_total_cost_usd.is_not(None),
    )


def _complete_savings_estimate(
    *,
    priced_rows: int,
    estimated_rows: int,
    benchmark_total: Decimal | None,
    provider_total: Decimal,
) -> str | None:
    if estimated_rows != priced_rows or benchmark_total is None:
        return None
    return str(Decimal(str(benchmark_total)) - Decimal(str(provider_total)))
