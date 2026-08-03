"""One-time backfill of historical ``benchmark_replay_cost_usd`` values.

The routing runtime computes benchmark replay costs for new requests at
write time. This script uses a windowed database replay once, for rows
written before that deployment, using current router configuration and
current catalog prices (matching the old Activity read-time estimate).

Preview with:

    uv run python scripts/backfill_benchmark_replay_costs.py

Apply once after inspecting the preview:

    uv run python scripts/backfill_benchmark_replay_costs.py --apply

A bare invocation never writes.
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass
from typing import Any

from sqlalchemy import CTE, ColumnElement, and_, case, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application.routing import ROUTING_PREFIX_FRESHNESS
from agent_host.application.routing_model_catalog import (
    RouterModelCost,
    RouterModelExecutionConfig,
    benchmark_replay_cost_expression,
    router_model_execution_configs,
)
from agent_host.db import ModelRouter, ModelRouterEnabledModel, RoutingRequest
from agent_host.db import build_async_engine, build_async_session_factory


@dataclass(frozen=True, slots=True)
class BenchmarkChoice:
    model_id: str
    cost: RouterModelCost


@dataclass(frozen=True, slots=True)
class BackfillResult:
    routers_considered: int
    benchmarks_resolved: int
    rows_matched: int
    rows_applied: int


async def most_expensive_enabled_model_per_router(
    session: AsyncSession,
    *,
    router_ids: tuple[str, ...],
) -> dict[str, BenchmarkChoice]:
    """Resolve each router's current most expensive enabled model."""
    if not router_ids:
        return {}

    links = (
        await session.execute(
            select(
                ModelRouterEnabledModel.router_id,
                ModelRouter.organization_id,
                ModelRouterEnabledModel.model_id,
                ModelRouterEnabledModel.fast_mode,
            )
            .join(ModelRouter, ModelRouter.id == ModelRouterEnabledModel.router_id)
            .where(ModelRouterEnabledModel.router_id.in_(router_ids))
        )
    ).all()
    if not links:
        return {}

    model_ids_by_org: dict[str, set[str]] = {}
    for row in links:
        model_ids_by_org.setdefault(str(row.organization_id), set()).add(
            str(row.model_id)
        )

    configs_by_org: dict[str, dict[str, RouterModelExecutionConfig]] = {}
    for organization_id, model_ids in model_ids_by_org.items():
        configs_by_org[organization_id] = await router_model_execution_configs(
            session,
            tuple(sorted(model_ids)),
            organization_id=organization_id,
        )

    benchmarks: dict[str, BenchmarkChoice] = {}
    for row in links:
        router_id = str(row.router_id)
        organization_id = str(row.organization_id)
        model_id = str(row.model_id)
        config = configs_by_org[organization_id].get(model_id)
        if config is None:
            continue
        cost = (
            config.fast_mode_cost
            if row.fast_mode and config.fast_mode_cost is not None
            else config.cost
        )
        current = benchmarks.get(router_id)
        if current is None or (cost.output, cost.input, model_id) > (
            current.cost.output,
            current.cost.input,
            current.model_id,
        ):
            benchmarks[router_id] = BenchmarkChoice(model_id=model_id, cost=cost)
    return benchmarks


def _replay_turns(router_id: str) -> CTE:
    prompt_tokens = (
        func.coalesce(RoutingRequest.provider_input_tokens, 0)
        + func.coalesce(RoutingRequest.provider_cache_read_tokens, 0)
        + func.coalesce(RoutingRequest.provider_cache_write_tokens, 0)
    )
    conversation_key = func.coalesce(
        func.nullif(RoutingRequest.conversation_id, ""), RoutingRequest.id
    )
    partition = (
        RoutingRequest.api_key_id,
        RoutingRequest.attributed_user_id,
        conversation_key,
    )
    ordering = (RoutingRequest.received_at, RoutingRequest.id)
    state_prompt_tokens = case(
        (RoutingRequest.prefix_hash.is_not(None), prompt_tokens), else_=None
    )
    state_received_at = case(
        (RoutingRequest.prefix_hash.is_not(None), RoutingRequest.received_at),
        else_=None,
    )
    return (
        select(
            RoutingRequest.id.label("request_id"),
            RoutingRequest.received_at.label("received_at"),
            prompt_tokens.label("prompt_tokens"),
            func.coalesce(RoutingRequest.provider_output_tokens, 0).label(
                "output_tokens"
            ),
            and_(
                RoutingRequest.benchmark_replay_cost_usd.is_(None),
                RoutingRequest.provider_pricing_known.is_(True),
                RoutingRequest.provider_total_cost_usd.is_not(None),
            ).label("needs_backfill"),
            func.max(state_prompt_tokens)
            .over(partition_by=partition, order_by=ordering, rows=(None, -1))
            .label("prior_depth"),
            func.max(state_received_at)
            .over(partition_by=partition, order_by=ordering, rows=(None, -1))
            .label("prior_received_at"),
        )
        .where(
            RoutingRequest.router_id == router_id,
            RoutingRequest.selected_model.is_not(None),
            RoutingRequest.selected_provider.is_not(None),
        )
        .cte("benchmark_replay_turns")
    )


def _seconds_between(
    session: AsyncSession,
    later: ColumnElement[Any],
    earlier: ColumnElement[Any],
) -> ColumnElement[Any]:
    if session.get_bind().dialect.name == "postgresql":
        return func.extract("epoch", later - earlier)
    return (func.julianday(later) - func.julianday(earlier)) * 86400


def _target_costs(
    session: AsyncSession,
    *,
    router_id: str,
    benchmark: BenchmarkChoice,
) -> CTE:
    turns = _replay_turns(router_id)
    warm_tokens = case(
        (turns.c.prior_received_at.is_(None), 0),
        (
            _seconds_between(session, turns.c.received_at, turns.c.prior_received_at)
            > ROUTING_PREFIX_FRESHNESS.total_seconds(),
            0,
        ),
        (turns.c.prior_depth < turns.c.prompt_tokens, turns.c.prior_depth),
        else_=turns.c.prompt_tokens,
    )
    cost_expr = benchmark_replay_cost_expression(
        cost=benchmark.cost,
        model_id=benchmark.model_id,
        warm_tokens_expr=warm_tokens,
        prompt_tokens_expr=turns.c.prompt_tokens,
        output_tokens_expr=turns.c.output_tokens,
    )
    return (
        select(turns.c.request_id, cost_expr.label("benchmark_replay_cost_usd"))
        .where(turns.c.needs_backfill.is_(True))
        .cte("benchmark_replay_targets")
    )


async def _target_count(
    session: AsyncSession,
    *,
    router_id: str,
    benchmark: BenchmarkChoice,
) -> int:
    targets = _target_costs(session, router_id=router_id, benchmark=benchmark)
    return int(await session.scalar(select(func.count()).select_from(targets)) or 0)


async def _apply_router_backfill(
    session: AsyncSession,
    *,
    router_id: str,
    benchmark: BenchmarkChoice,
) -> int:
    targets = _target_costs(session, router_id=router_id, benchmark=benchmark)
    matched = int(await session.scalar(select(func.count()).select_from(targets)) or 0)
    if matched == 0:
        return 0
    cost = (
        select(targets.c.benchmark_replay_cost_usd)
        .where(targets.c.request_id == RoutingRequest.id)
        .scalar_subquery()
    )
    result = await session.execute(
        update(RoutingRequest)
        .where(
            RoutingRequest.id.in_(select(targets.c.request_id)),
            RoutingRequest.benchmark_replay_cost_usd.is_(None),
        )
        .values(benchmark_replay_cost_usd=cost)
        .execution_options(synchronize_session=False)
    )
    await session.commit()
    return matched if result.rowcount < 0 else int(result.rowcount)


async def run_backfill(
    session: AsyncSession,
    *,
    apply: bool = False,
    progress: bool = False,
) -> BackfillResult:
    """Preview or apply the idempotent historical backfill."""
    router_ids = tuple(
        str(router_id)
        for router_id in (
            await session.scalars(
                select(RoutingRequest.router_id)
                .where(
                    RoutingRequest.router_id.is_not(None),
                    RoutingRequest.selected_model.is_not(None),
                    RoutingRequest.selected_provider.is_not(None),
                    RoutingRequest.benchmark_replay_cost_usd.is_(None),
                    RoutingRequest.provider_pricing_known.is_(True),
                    RoutingRequest.provider_total_cost_usd.is_not(None),
                )
                .distinct()
            )
        ).all()
    )
    benchmarks = await most_expensive_enabled_model_per_router(
        session, router_ids=router_ids
    )

    rows_matched = 0
    rows_applied = 0
    for router_id, benchmark in benchmarks.items():
        if apply:
            count = await _apply_router_backfill(
                session, router_id=router_id, benchmark=benchmark
            )
            rows_applied += count
        else:
            count = await _target_count(
                session, router_id=router_id, benchmark=benchmark
            )
        rows_matched += count
        if progress:
            action = "backfilled" if apply else "would backfill"
            print(f"{router_id}: {action} {count} rows using {benchmark.model_id}")

    if progress:
        unresolved = len(router_ids) - len(benchmarks)
        print(
            f"Matched {rows_matched} rows across {len(benchmarks)} routers; "
            f"{unresolved} routers lacked a current benchmark."
        )

    return BackfillResult(
        routers_considered=len(router_ids),
        benchmarks_resolved=len(benchmarks),
        rows_matched=rows_matched,
        rows_applied=rows_applied,
    )


async def _run(*, apply: bool) -> None:
    engine = build_async_engine()
    try:
        session_factory = build_async_session_factory(engine)
        async with session_factory() as session:
            await run_backfill(session, apply=apply, progress=True)
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write computed costs. Without this flag the command is a dry run.",
    )
    args = parser.parse_args()
    asyncio.run(_run(apply=args.apply))


if __name__ == "__main__":
    main()
