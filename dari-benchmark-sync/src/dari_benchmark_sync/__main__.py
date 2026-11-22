"""Sync every configured public benchmark source into Postgres.

Run with ``python -m dari_benchmark_sync [--strict]``.
"""

from __future__ import annotations

import argparse
import asyncio
import json

from agent_host.db import build_async_engine, build_async_session_factory

from .service import PublicBenchmarkEvalService


async def _run(strict: bool) -> None:
    engine = build_async_engine()
    try:
        session_factory = build_async_session_factory(engine)
        async with session_factory() as session:
            results = await PublicBenchmarkEvalService().sync_all(
                session, strict=strict
            )
        print(
            json.dumps(
                [
                    {
                        "eval_id": result.eval_id,
                        "score_count": result.score_count,
                        "inactive_score_count": result.inactive_score_count,
                        "skipped": result.skipped,
                        "error": result.error,
                        "unmapped_labels": list(result.unmapped_labels),
                    }
                    for result in results
                ],
                indent=2,
            )
        )
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Sync Dari-curated public benchmark eval scorecards."
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help=(
            "Fail when a fetched public benchmark source cannot be extracted or "
            "mapped. Unreachable sources are always skipped."
        ),
    )
    args = parser.parse_args()
    asyncio.run(_run(strict=args.strict))


if __name__ == "__main__":
    main()
