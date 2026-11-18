"""One-time stamp of ``benchmark_model_id`` on historical routing requests.

Requests priced by ``backfill_benchmark_replay_costs.py`` carry a replay
cost but no benchmark model. Activity's savings used to fill that in at read
time from each router's current most expensive enabled model; Activity now
runs in the gateway, which has no model catalog, so this writes the same
model onto those rows once. Run it before the gateway serves Activity, so
savings read the same.

Preview with:

    uv run python scripts/backfill_benchmark_model_ids.py

Apply once after inspecting the preview:

    uv run python scripts/backfill_benchmark_model_ids.py --apply

A bare invocation never writes.
"""

from __future__ import annotations

import argparse
import asyncio

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application.routing_activity.savings import (
    _benchmark_models_by_router,
)
from agent_host.db import RoutingRequest, build_async_engine, build_async_session_factory


def _unstamped():  # noqa: ANN202
    return (
        RoutingRequest.benchmark_replay_cost_usd.is_not(None),
        RoutingRequest.benchmark_model_id.is_(None),
        RoutingRequest.router_id.is_not(None),
    )


async def run_backfill(session: AsyncSession, *, apply: bool) -> int:
    """Stamp each unstamped priced row with its router's benchmark model."""
    counts = (
        await session.execute(
            select(RoutingRequest.router_id, func.count())
            .where(*_unstamped())
            .group_by(RoutingRequest.router_id)
        )
    ).all()
    benchmarks = await _benchmark_models_by_router(
        session, tuple(str(router_id) for router_id, _ in counts)
    )
    stamped = 0
    for router_id, count in counts:
        model = benchmarks.get(str(router_id))
        print(f"{router_id}: {count} rows -> {model or 'no priced enabled model; left alone'}")
        if model is None:
            continue
        stamped += count
        if apply:
            await session.execute(
                update(RoutingRequest)
                .where(*_unstamped(), RoutingRequest.router_id == router_id)
                .values(benchmark_model_id=model)
                .execution_options(synchronize_session=False)
            )
    if apply:
        await session.commit()
    print(f"{'stamped' if apply else 'would stamp'} {stamped} rows")
    return stamped


async def _main(apply: bool) -> None:
    engine = build_async_engine()
    try:
        session_factory = build_async_session_factory(engine)
        async with session_factory() as session:
            await run_backfill(session, apply=apply)
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write the benchmark models. Without this flag the command is a dry run.",
    )
    args = parser.parse_args()
    asyncio.run(_main(args.apply))


if __name__ == "__main__":
    main()
