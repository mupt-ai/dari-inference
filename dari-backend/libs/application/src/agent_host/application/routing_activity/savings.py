"""Cache-aware savings estimates for routing activity."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application.routing_model_catalog import (
    RouterModelCost,
    router_model_execution_configs,
)
from agent_host.db import ModelRouterEnabledModel, RoutingRequest

from .query import ActivityCriteria

_MTOK = Decimal("1000000")


@dataclass(frozen=True, slots=True)
class RoutingActivitySavings:
    by_model: dict[tuple[str, str], str]
    total: str | None


@dataclass(frozen=True, slots=True)
class _PricedUsage:
    router_id: str
    model: str
    provider: str
    input_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    output_tokens: int
    spend_usd: Decimal


async def load_savings_estimates(
    session: AsyncSession,
    *,
    organization_id: str,
    criteria: ActivityCriteria,
) -> RoutingActivitySavings:
    """Estimate savings for known-priced activity against each router's benchmark."""
    usage = await _load_priced_usage(session, criteria)
    if not usage:
        return RoutingActivitySavings(by_model={}, total=None)

    benchmarks = await _load_router_benchmarks(
        session,
        organization_id=organization_id,
        router_ids=tuple(dict.fromkeys(item.router_id for item in usage)),
    )
    savings_by_model: dict[tuple[str, str], Decimal] = {}
    total = Decimal("0")
    found = False
    for item in usage:
        benchmark = benchmarks.get(item.router_id)
        if benchmark is None:
            continue
        benchmark_model_id, benchmark_cost = benchmark
        savings = _savings_vs_model(
            item,
            benchmark_model_id=benchmark_model_id,
            benchmark_cost=benchmark_cost,
        )
        key = (item.model, item.provider)
        savings_by_model[key] = savings_by_model.get(key, Decimal("0")) + savings
        total += savings
        found = True

    return RoutingActivitySavings(
        by_model={key: str(value) for key, value in savings_by_model.items()},
        total=str(total) if found else None,
    )


async def _load_priced_usage(
    session: AsyncSession,
    criteria: ActivityCriteria,
) -> tuple[_PricedUsage, ...]:
    rows = (
        await session.execute(
            select(
                RoutingRequest.router_id,
                RoutingRequest.selected_model,
                RoutingRequest.selected_provider,
                func.coalesce(func.sum(RoutingRequest.provider_input_tokens), 0).label(
                    "input_tokens"
                ),
                func.coalesce(
                    func.sum(RoutingRequest.provider_cache_read_tokens), 0
                ).label("cache_read_tokens"),
                func.coalesce(
                    func.sum(RoutingRequest.provider_cache_write_tokens), 0
                ).label("cache_write_tokens"),
                func.coalesce(func.sum(RoutingRequest.provider_output_tokens), 0).label(
                    "output_tokens"
                ),
                func.sum(RoutingRequest.provider_total_cost_usd).label(
                    "provider_spend"
                ),
            )
            .where(
                *criteria,
                RoutingRequest.router_id.is_not(None),
                RoutingRequest.selected_model.is_not(None),
                RoutingRequest.selected_provider.is_not(None),
                RoutingRequest.provider_pricing_known.is_(True),
                RoutingRequest.provider_total_cost_usd.is_not(None),
            )
            .group_by(
                RoutingRequest.router_id,
                RoutingRequest.selected_model,
                RoutingRequest.selected_provider,
            )
        )
    ).all()
    return tuple(
        _PricedUsage(
            router_id=str(row.router_id),
            model=str(row.selected_model),
            provider=str(row.selected_provider),
            input_tokens=int(row.input_tokens),
            cache_read_tokens=int(row.cache_read_tokens),
            cache_write_tokens=int(row.cache_write_tokens),
            output_tokens=int(row.output_tokens),
            spend_usd=Decimal(str(row.provider_spend)),
        )
        for row in rows
    )


async def _load_router_benchmarks(
    session: AsyncSession,
    *,
    organization_id: str,
    router_ids: tuple[str, ...],
) -> dict[str, tuple[str, RouterModelCost]]:
    links = (
        await session.execute(
            select(
                ModelRouterEnabledModel.router_id,
                ModelRouterEnabledModel.model_id,
                ModelRouterEnabledModel.fast_mode,
            ).where(ModelRouterEnabledModel.router_id.in_(router_ids))
        )
    ).all()
    configs = await router_model_execution_configs(
        session,
        tuple(dict.fromkeys(str(row.model_id) for row in links)),
        organization_id=organization_id,
    )

    benchmarks: dict[str, tuple[str, RouterModelCost]] = {}
    for row in links:
        router_id = str(row.router_id)
        model_id = str(row.model_id)
        config = configs.get(model_id)
        if config is None:
            continue
        cost = (
            config.fast_mode_cost
            if row.fast_mode and config.fast_mode_cost is not None
            else config.cost
        )
        candidate = (model_id, cost)
        current = benchmarks.get(router_id)
        if current is None or (cost.output, cost.input, model_id) > (
            current[1].output,
            current[1].input,
            current[0],
        ):
            benchmarks[router_id] = candidate
    return benchmarks


def _savings_vs_model(
    usage: _PricedUsage,
    *,
    benchmark_model_id: str,
    benchmark_cost: RouterModelCost,
) -> Decimal:
    if usage.model == benchmark_model_id:
        return Decimal("0")
    hypothetical = (
        Decimal(usage.input_tokens) * Decimal(str(benchmark_cost.input))
        + Decimal(usage.cache_read_tokens) * Decimal(str(_cached_rate(benchmark_cost)))
        + Decimal(usage.cache_write_tokens)
        * Decimal(str(_cache_write_rate(benchmark_cost)))
        + Decimal(usage.output_tokens) * Decimal(str(benchmark_cost.output))
    ) / _MTOK
    return max(hypothetical - usage.spend_usd, Decimal("0"))


def _cached_rate(cost: RouterModelCost) -> float:
    return cost.cached_input if cost.cached_input is not None else cost.input


def _cache_write_rate(cost: RouterModelCost) -> float:
    return cost.cache_write if cost.cache_write is not None else cost.input
