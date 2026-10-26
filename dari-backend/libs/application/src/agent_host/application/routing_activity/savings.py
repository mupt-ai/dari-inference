"""Forward-looking savings aggregates for routing activity.

The routing runtime computes each completed request's sticky-benchmark cost
while it still has the synchronized conversation prefix state. Activity reads
only aggregate those persisted per-request costs against observed provider
spend; they never reconstruct conversation history.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application.routing_model_catalog import (
    RouterModelCost,
    router_model_execution_configs,
)
from agent_host.contracts import ReasoningEffort
from agent_host.db import ModelRouter, ModelRouterEnabledModel, RoutingRequest

from .query import ActivityCriteria
from .sql import activity_thinking_level, thinking_level_value

# Selected model, thinking level, and provider.
SavingsRouteKey = tuple[str, ReasoningEffort | None, str]


@dataclass(frozen=True, slots=True)
class RoutingActivitySavings:
    by_model: dict[SavingsRouteKey, str]
    total: str | None


async def load_savings_estimates(
    session: AsyncSession,
    *,
    criteria: ActivityCriteria,
) -> RoutingActivitySavings:
    """Sum persisted benchmark cost minus provider spend within the filters."""
    thinking_level = activity_thinking_level()
    rows = (
        await session.execute(
            select(
                RoutingRequest.router_id,
                RoutingRequest.selected_model.label("model"),
                thinking_level.label("thinking_level"),
                RoutingRequest.selected_provider.label("provider"),
                RoutingRequest.benchmark_model_id.label("benchmark_model"),
                *_savings_aggregate_columns(),
            )
            .where(*_savings_criteria(criteria))
            .group_by(
                RoutingRequest.router_id,
                RoutingRequest.selected_model,
                thinking_level,
                RoutingRequest.selected_provider,
                RoutingRequest.benchmark_model_id,
            )
        )
    ).all()

    benchmark_models = await _benchmark_models_by_router(
        session,
        tuple(
            dict.fromkeys(
                str(row.router_id)
                for row in rows
                if row.router_id is not None and row.benchmark_model is None
            )
        ),
    )
    savings_by_model: dict[SavingsRouteKey, Decimal] = {}
    incomplete_models: set[SavingsRouteKey] = set()
    complete = bool(rows)
    total = Decimal("0")
    for row in rows:
        key = (
            str(row.model),
            thinking_level_value(row.thinking_level),
            str(row.provider),
        )
        savings = _complete_savings_estimate(
            priced_rows=row.priced_rows,
            estimated_rows=row.estimated_rows,
            benchmark_total=row.benchmark_total,
            provider_total=row.provider_total,
        )
        if savings is None:
            complete = False
            incomplete_models.add(key)
            continue
        value = _clamp_benchmark_model_savings(
            Decimal(savings),
            nonpositive_savings=Decimal(str(row.nonpositive_savings_total)),
            selected_model=key[0],
            benchmark_model=(
                str(row.benchmark_model)
                if row.benchmark_model is not None
                else benchmark_models.get(str(row.router_id))
                if row.router_id is not None
                else None
            ),
        )
        savings_by_model[key] = savings_by_model.get(key, Decimal("0")) + value
        total += value

    return RoutingActivitySavings(
        by_model={
            key: str(value)
            for key, value in savings_by_model.items()
            if key not in incomplete_models
        },
        total=str(total) if complete else None,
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
                RoutingRequest.selected_model.label("model"),
                RoutingRequest.benchmark_model_id.label("benchmark_model"),
                *_savings_aggregate_columns(),
            )
            .where(*_savings_criteria(criteria), RoutingRequest.router_id.is_not(None))
            .group_by(
                RoutingRequest.router_id,
                RoutingRequest.selected_model,
                RoutingRequest.benchmark_model_id,
            )
        )
    ).all()
    benchmark_models = await _benchmark_models_by_router(
        session,
        tuple(
            dict.fromkeys(
                str(row.router_id) for row in rows if row.benchmark_model is None
            )
        ),
    )
    totals: dict[str, Decimal] = {}
    incomplete: set[str] = set()
    for row in rows:
        router_id = str(row.router_id)
        savings = _complete_savings_estimate(
            priced_rows=row.priced_rows,
            estimated_rows=row.estimated_rows,
            benchmark_total=row.benchmark_total,
            provider_total=row.provider_total,
        )
        if savings is None:
            incomplete.add(router_id)
            continue
        value = _clamp_benchmark_model_savings(
            Decimal(savings),
            nonpositive_savings=Decimal(str(row.nonpositive_savings_total)),
            selected_model=str(row.model),
            benchmark_model=(
                str(row.benchmark_model)
                if row.benchmark_model is not None
                else benchmark_models.get(router_id)
            ),
        )
        totals[router_id] = totals.get(router_id, Decimal("0")) + value
    return {
        router_id: None if router_id in incomplete else str(total)
        for router_id, total in totals.items()
    } | {router_id: None for router_id in incomplete if router_id not in totals}


async def _benchmark_models_by_router(
    session: AsyncSession,
    router_ids: tuple[str, ...],
) -> dict[str, str]:
    if not router_ids:
        return {}
    links = (
        await session.execute(
            select(
                ModelRouterEnabledModel.router_id,
                ModelRouter.organization_id,
                ModelRouterEnabledModel.model_id,
                ModelRouterEnabledModel.provider,
                ModelRouterEnabledModel.fast_mode,
            )
            .join(ModelRouter, ModelRouter.id == ModelRouterEnabledModel.router_id)
            .where(ModelRouterEnabledModel.router_id.in_(router_ids))
        )
    ).all()
    rows_by_router: dict[str, list[Any]] = {}
    for row in links:
        rows_by_router.setdefault(str(row.router_id), []).append(row)

    benchmarks: dict[str, tuple[str, RouterModelCost]] = {}
    for router_id, rows in rows_by_router.items():
        bindings = {str(row.model_id): str(row.provider) for row in rows}
        configs = await router_model_execution_configs(
            session,
            tuple(bindings),
            organization_id=str(rows[0].organization_id),
            model_providers=bindings,
        )
        for row in rows:
            model_id = str(row.model_id)
            config = configs.get(model_id)
            if config is None:
                continue
            cost = (
                config.fast_mode_cost
                if row.fast_mode and config.fast_mode_cost is not None
                else config.cost
            )
            current = benchmarks.get(router_id)
            if current is None or (cost.output, cost.input, model_id) > (
                current[1].output,
                current[1].input,
                current[0],
            ):
                benchmarks[router_id] = (model_id, cost)
    return {router_id: benchmark[0] for router_id, benchmark in benchmarks.items()}


def _clamp_benchmark_model_savings(
    savings: Decimal,
    *,
    nonpositive_savings: Decimal,
    selected_model: str,
    benchmark_model: str | None,
) -> Decimal:
    # A benchmark-model step's counterfactual is the step itself, so any
    # replay delta is estimator drift, not savings. The one real signal is a
    # switch back onto the benchmark: the sticky replay kept its cache warm,
    # while the actual step had to rebuild it, so that overspend stays.
    if selected_model == benchmark_model:
        return nonpositive_savings
    return savings


def _savings_aggregate_columns():
    per_request_savings = (
        RoutingRequest.benchmark_replay_cost_usd
        - RoutingRequest.provider_total_cost_usd
    )
    return (
        func.count(RoutingRequest.id).label("priced_rows"),
        func.count(RoutingRequest.benchmark_replay_cost_usd).label("estimated_rows"),
        func.sum(RoutingRequest.benchmark_replay_cost_usd).label("benchmark_total"),
        func.sum(RoutingRequest.provider_total_cost_usd).label("provider_total"),
        func.sum(
            case(
                (
                    (RoutingRequest.model_switched.is_(True))
                    & (per_request_savings < 0),
                    per_request_savings,
                ),
                else_=0,
            )
        ).label("nonpositive_savings_total"),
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
