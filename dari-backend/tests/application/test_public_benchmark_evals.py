from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool
import pytest

from agent_host.application.public_benchmark_evals import (
    PublicBenchmarkEvalService,
    SWE_BENCH_EVAL_ID,
)
from agent_host.application.public_benchmark_evals.benchmarks.registry import (
    PUBLIC_BENCHMARK_EVALS,
)
from agent_host.application.public_benchmark_evals.benchmarks.swe_bench.extractor import (
    extract_results,
)
from agent_host.application.public_benchmark_evals.service import BenchmarkFetchError
from agent_host.db import Eval, EvalScore, metadata


SWE_BENCH_PAYLOAD: Mapping[str, object] = {
    "leaderboards": [
        {
            "name": "Verified",
            "results": [
                {
                    "name": "mini-SWE-agent + o3 (2025-04-16)",
                    "resolved": 58.4,
                    "date": "2025-07-26",
                    "cost": 24.25,
                },
                {
                    "name": "mini-SWE-agent + o3 older",
                    "resolved": 57.0,
                    "date": "2025-01-01",
                },
                {
                    "name": "mini-SWE-agent + o3-mini (2025-04-16)",
                    "resolved": 99.0,
                    "date": "2025-12-01",
                },
                {
                    "name": "OpenHands + Qwen3-Coder-480B-A35B-Instruct",
                    "resolved": 69.6,
                    "date": "2025-08-05",
                },
                {
                    "name": "mini-SWE-agent + Claude 4.5 Haiku (high reasoning)",
                    "resolved": 66.6,
                    "date": "2026-02-17",
                },
            ],
        }
    ]
}


class FakeFetchClient:
    def __init__(self, payload: Mapping[str, object] | None = None) -> None:
        self.payload = payload
        self.calls = 0

    async def fetch_json(
        self, url: str, *, max_bytes: int, timeout_seconds: float
    ) -> Mapping[str, object]:
        self.calls += 1
        if self.payload is None:
            raise BenchmarkFetchError("source unavailable")
        return self.payload


async def _build_sqlite_engine_and_factory() -> tuple[
    AsyncEngine, async_sessionmaker[AsyncSession]
]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def test_swe_bench_extractor_uses_only_mini_swe_verified_aliases() -> None:
    results = extract_results(SWE_BENCH_PAYLOAD)

    by_model = {result.model_id: result for result in results}
    assert by_model["openai/o3"].score == 58.4
    assert by_model["openai/o3"].row_name == "mini-SWE-agent + o3 (2025-04-16)"
    assert by_model["anthropic/claude-haiku-4-5"].score == 66.6
    assert "openrouter/qwen/qwen3.7-max" not in by_model


@pytest.mark.asyncio
async def test_public_benchmark_service_syncs_global_eval_scores() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    fetch_client = FakeFetchClient(SWE_BENCH_PAYLOAD)
    service = PublicBenchmarkEvalService(fetch_client)
    try:
        async with session_factory() as session:
            results = await service.sync_all(session, strict=True)
            eval_record = await session.get(Eval, SWE_BENCH_EVAL_ID)
            score_rows = (
                await session.execute(
                    select(EvalScore)
                    .where(EvalScore.eval_id == SWE_BENCH_EVAL_ID)
                    .order_by(EvalScore.model_id.asc())
                )
            ).scalars()
            scores = list(score_rows)
    finally:
        await engine.dispose()

    assert results[0].eval_id == SWE_BENCH_EVAL_ID
    assert results[0].score_count == 2
    assert fetch_client.calls == 1
    assert eval_record is not None
    assert eval_record.visibility == "global"
    assert eval_record.source_kind == "dari_curated"
    assert eval_record.name == PUBLIC_BENCHMARK_EVALS[SWE_BENCH_EVAL_ID].name
    assert [score.model_id for score in scores] == [
        "anthropic/claude-haiku-4-5",
        "openai/o3",
    ]
    assert scores[1].notes == "mini-SWE-agent + o3 (2025-04-16), 2025-07-26"
    assert scores[0].metadata_json["public_benchmark"] is True
    assert scores[0].metadata_json["sync_status"] == "active"


@pytest.mark.asyncio
async def test_public_benchmark_service_marks_missing_rows_inactive() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    service = PublicBenchmarkEvalService(FakeFetchClient(SWE_BENCH_PAYLOAD))
    try:
        async with session_factory() as session:
            await service.sync_all(session, strict=True)
            second_payload = {
                "leaderboards": [
                    {
                        "name": "Verified",
                        "results": [
                            {
                                "name": "mini-SWE-agent + o3 (2025-04-16)",
                                "resolved": 58.4,
                            }
                        ],
                    }
                ]
            }
            service = PublicBenchmarkEvalService(FakeFetchClient(second_payload))
            results = await service.sync_all(session, strict=True)
            scores = list(
                (
                    await session.execute(
                        select(EvalScore).where(EvalScore.eval_id == SWE_BENCH_EVAL_ID)
                    )
                ).scalars()
            )
    finally:
        await engine.dispose()

    by_model = {score.model_id: score for score in scores}
    assert results[0].inactive_score_count == 1
    assert by_model["openai/o3"].metadata_json["sync_status"] == "active"
    assert (
        by_model["anthropic/claude-haiku-4-5"].metadata_json["sync_status"]
        == "inactive"
    )


@pytest.mark.asyncio
async def test_public_benchmark_service_skips_unavailable_sources() -> None:
    service = PublicBenchmarkEvalService(FakeFetchClient())
    engine, session_factory = await _build_sqlite_engine_and_factory()
    try:
        async with session_factory() as session:
            results = await service.sync_all(session)
    finally:
        await engine.dispose()

    assert results[0].skipped is True
    assert results[0].error == "source unavailable"


@pytest.mark.asyncio
async def test_public_benchmark_service_hides_disabled_config() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    try:
        async with session_factory() as session:
            await PublicBenchmarkEvalService(
                FakeFetchClient(SWE_BENCH_PAYLOAD)
            ).sync_all(session, strict=True)
            disabled_config = replace(
                PUBLIC_BENCHMARK_EVALS[SWE_BENCH_EVAL_ID], enabled=False
            )
            fetch_client = FakeFetchClient(SWE_BENCH_PAYLOAD)
            results = await PublicBenchmarkEvalService(
                fetch_client, configs={SWE_BENCH_EVAL_ID: disabled_config}
            ).sync_all(session, strict=True)
            eval_record = await session.get(Eval, SWE_BENCH_EVAL_ID)
    finally:
        await engine.dispose()

    assert results[0].eval_id == SWE_BENCH_EVAL_ID
    assert results[0].skipped is True
    assert fetch_client.calls == 0
    assert eval_record is not None
    assert eval_record.deleted_at is not None


@pytest.mark.asyncio
async def test_public_benchmark_service_hides_removed_config() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    try:
        async with session_factory() as session:
            await PublicBenchmarkEvalService(
                FakeFetchClient(SWE_BENCH_PAYLOAD)
            ).sync_all(session, strict=True)
            fetch_client = FakeFetchClient(SWE_BENCH_PAYLOAD)
            results = await PublicBenchmarkEvalService(
                fetch_client, configs={}
            ).sync_all(session, strict=True)
            eval_record = await session.get(Eval, SWE_BENCH_EVAL_ID)
    finally:
        await engine.dispose()

    assert results[0].eval_id == SWE_BENCH_EVAL_ID
    assert results[0].skipped is True
    assert fetch_client.calls == 0
    assert eval_record is not None
    assert eval_record.deleted_at is not None


@pytest.mark.asyncio
async def test_public_benchmark_service_reenables_soft_deleted_config() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    try:
        async with session_factory() as session:
            await PublicBenchmarkEvalService(
                FakeFetchClient(SWE_BENCH_PAYLOAD)
            ).sync_all(session, strict=True)
            disabled_config = replace(
                PUBLIC_BENCHMARK_EVALS[SWE_BENCH_EVAL_ID], enabled=False
            )
            await PublicBenchmarkEvalService(
                FakeFetchClient(SWE_BENCH_PAYLOAD),
                configs={SWE_BENCH_EVAL_ID: disabled_config},
            ).sync_all(session, strict=True)
            results = await PublicBenchmarkEvalService(
                FakeFetchClient(SWE_BENCH_PAYLOAD)
            ).sync_all(session, strict=True)
            eval_record = await session.get(Eval, SWE_BENCH_EVAL_ID)
    finally:
        await engine.dispose()

    assert results[0].eval_id == SWE_BENCH_EVAL_ID
    assert results[0].skipped is False
    assert eval_record is not None
    assert eval_record.deleted_at is None


@pytest.mark.asyncio
async def test_public_benchmark_strict_sync_does_not_partially_apply_config() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    try:
        async with session_factory() as session:
            await PublicBenchmarkEvalService(
                FakeFetchClient(SWE_BENCH_PAYLOAD)
            ).sync_all(session, strict=True)
            disabled_config = replace(
                PUBLIC_BENCHMARK_EVALS[SWE_BENCH_EVAL_ID], enabled=False
            )
            failing_config = replace(
                PUBLIC_BENCHMARK_EVALS[SWE_BENCH_EVAL_ID],
                id="evl_public_failing_benchmark",
                enabled=True,
            )
            with pytest.raises(BenchmarkFetchError):
                await PublicBenchmarkEvalService(
                    FakeFetchClient(),
                    configs={
                        SWE_BENCH_EVAL_ID: disabled_config,
                        failing_config.id: failing_config,
                    },
                ).sync_all(session, strict=True)
            eval_record = await session.get(Eval, SWE_BENCH_EVAL_ID)
    finally:
        await engine.dispose()

    assert eval_record is not None
    assert eval_record.deleted_at is None
