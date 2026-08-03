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
                func.count(RoutingRequest.id).label("priced_rows"),
                func.count(RoutingRequest.benchmark_replay_cost_usd).label(
                    "estimated_rows"
                ),
                func.sum(RoutingRequest.benchmark_replay_cost_usd).label(
                    "benchmark_total"
                ),
                func.sum(RoutingRequest.provider_total_cost_usd).label(
                    "provider_total"
                ),
            )
            .where(
                *criteria,
                RoutingRequest.selected_model.is_not(None),
                RoutingRequest.selected_provider.is_not(None),
                RoutingRequest.provider_pricing_known.is_(True),
                RoutingRequest.provider_total_cost_usd.is_not(None),
            )
            .group_by(
                RoutingRequest.selected_model,
                RoutingRequest.selected_provider,
            )
        )
    ).all()

    savings_by_model: dict[tuple[str, str], str] = {}
    total = Decimal("0")
    complete = bool(rows)
    for row in rows:
        if row.estimated_rows != row.priced_rows or row.benchmark_total is None:
            complete = False
            continue
        savings = Decimal(str(row.benchmark_total)) - Decimal(str(row.provider_total))
        savings_by_model[(str(row.model), str(row.provider))] = str(savings)
        total += savings

    return RoutingActivitySavings(
        by_model=savings_by_model,
        total=str(total) if complete else None,
    )
