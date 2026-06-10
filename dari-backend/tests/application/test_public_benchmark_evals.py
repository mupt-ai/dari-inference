from __future__ import annotations

from dataclasses import replace
import json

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
    SWE_BENCH_PRO_PRIVATE_EVAL_ID,
    SWE_BENCH_PRO_PUBLIC_EVAL_ID,
)
from agent_host.application.public_benchmark_evals.benchmarks.registry import (
    PUBLIC_BENCHMARK_EVALS,
)
from agent_host.application.public_benchmark_evals.benchmarks.swe_bench_pro_private.extractor import (
    extract_results as extract_private_results,
)
from agent_host.application.public_benchmark_evals.benchmarks.swe_bench_pro_public.extractor import (
    extract_results as extract_public_results,
)
from agent_host.application.public_benchmark_evals.service import BenchmarkFetchError
from agent_host.db import Eval, EvalScore, metadata


SWE_BENCH_PRO_PUBLIC_ENTRIES = [
    {
        "model": "claude-4-5-Sonnet",
        "rank": 4,
        "score": 43.6,
        "confidenceInterval_upper": 3.6,
        "company": "anthropic",
        "createdAt": "2025-09-19T22:01:07.000Z",
    },
    {
        "model": "claude-4-5-haiku",
        "rank": 4,
        "score": 39.45,
        "confidenceInterval_upper": 3.55,
        "company": "anthropic",
        "createdAt": "2025-09-19T22:01:10.000Z",
    },
    {
        "model": "gemini-3.1-pro (thinking)*",
        "rank": 3,
        "score": 46.1,
        "confidenceInterval_upper": 3.6,
        "company": "google",
        "createdAt": "2026-04-08T17:04:51.000Z",
    },
    {
        "model": "gpt-5.4 (xHigh)*",
        "rank": 1,
        "score": 59.1,
        "confidenceInterval_upper": 3.56,
        "company": "openai",
        "createdAt": "2026-04-08T17:04:48.000Z",
    },
]
SWE_BENCH_PRO_PRIVATE_ENTRIES = [
    {
        "model": "gemini-3.1-pro (thinking)*",
        "rank": 3,
        "score": 32.2,
        "confidenceInterval_upper": 5.69,
        "company": "google",
        "createdAt": "2026-04-08T17:07:49.000Z",
    },
    {
        "model": "gpt-5.4(xHigh)*",
        "rank": 1,
        "score": 43.4,
        "confidenceInterval_upper": 6.03,
        "company": "openai",
        "createdAt": "2026-04-08T17:07:48.000Z",
    },
    {
        "model": "Claude Sonnet 4",
        "rank": 10,
        "score": 9.06,
        "confidenceInterval_upper": 3.39,
        "company": "anthropic",
        "createdAt": "2025-09-19T22:04:25.000Z",
    },
]


def _scale_source_text(entries: list[dict[str, object]]) -> str:
    return (
        'self.__next_f.push([1,"\\"entries\\":'
        + json.dumps(entries).replace('"', '\\"')
        + ',\\"colorConfig\\":[]"])'
    )


SWE_BENCH_PRO_PUBLIC_SOURCE_TEXT = _scale_source_text(SWE_BENCH_PRO_PUBLIC_ENTRIES)
SWE_BENCH_PRO_PRIVATE_SOURCE_TEXT = _scale_source_text(SWE_BENCH_PRO_PRIVATE_ENTRIES)
PUBLIC_ONLY_CONFIGS = {
    SWE_BENCH_PRO_PUBLIC_EVAL_ID: PUBLIC_BENCHMARK_EVALS[SWE_BENCH_PRO_PUBLIC_EVAL_ID]
}
PRIVATE_ONLY_CONFIGS = {
    SWE_BENCH_PRO_PRIVATE_EVAL_ID: PUBLIC_BENCHMARK_EVALS[SWE_BENCH_PRO_PRIVATE_EVAL_ID]
}
SCALE_SOURCE_BY_URL = {
    PUBLIC_BENCHMARK_EVALS[SWE_BENCH_PRO_PRIVATE_EVAL_ID].source_url: (
        SWE_BENCH_PRO_PRIVATE_SOURCE_TEXT
    ),
    PUBLIC_BENCHMARK_EVALS[SWE_BENCH_PRO_PUBLIC_EVAL_ID].source_url: (
        SWE_BENCH_PRO_PUBLIC_SOURCE_TEXT
    ),
}


class FakeFetchClient:
    def __init__(self, source_text: str | dict[str, str] | None = None) -> None:
        self.source_text = source_text
        self.calls = 0

    async def fetch_text(
        self, url: str, *, max_bytes: int, timeout_seconds: float
    ) -> str:
        self.calls += 1
        if self.source_text is None:
            raise BenchmarkFetchError("source unavailable")
        if isinstance(self.source_text, dict):
            source_text = self.source_text.get(url)
            if source_text is None:
                raise BenchmarkFetchError("source unavailable")
            return source_text
        return self.source_text


async def _build_sqlite_engine_and_factory() -> tuple[
    AsyncEngine, async_sessionmaker[AsyncSession]
]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def test_swe_bench_pro_public_extractor_uses_only_reviewed_aliases() -> None:
    results = extract_public_results(SWE_BENCH_PRO_PUBLIC_SOURCE_TEXT)

    by_model = {result.model_id: result for result in results}
    assert by_model["anthropic/claude-sonnet-4-5"].score == 43.6
    assert by_model["anthropic/claude-sonnet-4-5"].row_name == "claude-4-5-Sonnet"
    assert by_model["anthropic/claude-haiku-4-5"].score == 39.45
    assert by_model["openrouter/google/gemini-3.1-pro-preview"].score == 46.1
    assert "openai/gpt-5.4-mini" not in by_model


def test_swe_bench_pro_private_extractor_uses_only_reviewed_aliases() -> None:
    results = extract_private_results(SWE_BENCH_PRO_PRIVATE_SOURCE_TEXT)

    by_model = {result.model_id: result for result in results}
    assert set(by_model) == {"openrouter/google/gemini-3.1-pro-preview"}
    assert by_model["openrouter/google/gemini-3.1-pro-preview"].score == 32.2
    assert by_model["openrouter/google/gemini-3.1-pro-preview"].date == "2026-04-08"
    assert "openai/gpt-5.4-mini" not in by_model
    assert "anthropic/claude-sonnet-4-5" not in by_model


@pytest.mark.asyncio
async def test_public_benchmark_service_syncs_global_eval_scores() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    fetch_client = FakeFetchClient(SCALE_SOURCE_BY_URL)
    service = PublicBenchmarkEvalService(fetch_client)
    try:
        async with session_factory() as session:
            results = await service.sync_all(session, strict=True)
            public_eval = await session.get(Eval, SWE_BENCH_PRO_PUBLIC_EVAL_ID)
            private_eval = await session.get(Eval, SWE_BENCH_PRO_PRIVATE_EVAL_ID)
            scores = list(
                (
                    await session.execute(
                        select(EvalScore).order_by(
                            EvalScore.eval_id.asc(), EvalScore.model_id.asc()
                        )
                    )
                ).scalars()
            )
    finally:
        await engine.dispose()

    by_result = {result.eval_id: result for result in results}
    assert by_result[SWE_BENCH_PRO_PRIVATE_EVAL_ID].score_count == 1
    assert by_result[SWE_BENCH_PRO_PUBLIC_EVAL_ID].score_count == 3
    assert fetch_client.calls == 2
    assert public_eval is not None
    assert private_eval is not None
    assert public_eval.visibility == "global"
    assert private_eval.visibility == "global"
    assert public_eval.source_kind == "dari_curated"
    assert private_eval.source_kind == "dari_curated"
    assert public_eval.name == PUBLIC_BENCHMARK_EVALS[SWE_BENCH_PRO_PUBLIC_EVAL_ID].name
    assert (
        private_eval.name == PUBLIC_BENCHMARK_EVALS[SWE_BENCH_PRO_PRIVATE_EVAL_ID].name
    )
    by_eval = {
        eval_id: [score for score in scores if score.eval_id == eval_id]
        for eval_id in (SWE_BENCH_PRO_PRIVATE_EVAL_ID, SWE_BENCH_PRO_PUBLIC_EVAL_ID)
    }
    assert [score.model_id for score in by_eval[SWE_BENCH_PRO_PUBLIC_EVAL_ID]] == [
        "anthropic/claude-haiku-4-5",
        "anthropic/claude-sonnet-4-5",
        "openrouter/google/gemini-3.1-pro-preview",
    ]
    assert [score.model_id for score in by_eval[SWE_BENCH_PRO_PRIVATE_EVAL_ID]] == [
        "openrouter/google/gemini-3.1-pro-preview"
    ]
    assert (
        by_eval[SWE_BENCH_PRO_PUBLIC_EVAL_ID][1].notes
        == "claude-4-5-Sonnet, 2025-09-19"
    )
    assert (
        by_eval[SWE_BENCH_PRO_PRIVATE_EVAL_ID][0].notes
        == "gemini-3.1-pro (thinking)*, 2026-04-08"
    )
    assert (
        by_eval[SWE_BENCH_PRO_PUBLIC_EVAL_ID][0].metadata_json["public_benchmark"]
        is True
    )
    assert (
        by_eval[SWE_BENCH_PRO_PUBLIC_EVAL_ID][0].metadata_json["sync_status"]
        == "active"
    )


@pytest.mark.asyncio
async def test_public_benchmark_service_marks_missing_rows_inactive() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    service = PublicBenchmarkEvalService(
        FakeFetchClient(SWE_BENCH_PRO_PUBLIC_SOURCE_TEXT), configs=PUBLIC_ONLY_CONFIGS
    )
    try:
        async with session_factory() as session:
            await service.sync_all(session, strict=True)
            second_source_text = (
                'self.__next_f.push([1,"\\"entries\\":'
                + json.dumps([SWE_BENCH_PRO_PUBLIC_ENTRIES[0]]).replace('"', '\\"')
                + ',\\"colorConfig\\":[]"])'
            )
            service = PublicBenchmarkEvalService(
                FakeFetchClient(second_source_text), configs=PUBLIC_ONLY_CONFIGS
            )
            results = await service.sync_all(session, strict=True)
            scores = list(
                (
                    await session.execute(
                        select(EvalScore).where(
                            EvalScore.eval_id == SWE_BENCH_PRO_PUBLIC_EVAL_ID
                        )
                    )
                ).scalars()
            )
    finally:
        await engine.dispose()

    by_model = {score.model_id: score for score in scores}
    assert results[0].inactive_score_count == 2
    assert (
        by_model["anthropic/claude-sonnet-4-5"].metadata_json["sync_status"] == "active"
    )
    assert (
        by_model["anthropic/claude-haiku-4-5"].metadata_json["sync_status"]
        == "inactive"
    )


@pytest.mark.asyncio
async def test_public_benchmark_service_skips_unavailable_sources() -> None:
    service = PublicBenchmarkEvalService(FakeFetchClient(), configs=PUBLIC_ONLY_CONFIGS)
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
                FakeFetchClient(SWE_BENCH_PRO_PUBLIC_SOURCE_TEXT),
                configs=PUBLIC_ONLY_CONFIGS,
            ).sync_all(session, strict=True)
            disabled_config = replace(
                PUBLIC_BENCHMARK_EVALS[SWE_BENCH_PRO_PUBLIC_EVAL_ID], enabled=False
            )
            fetch_client = FakeFetchClient(SWE_BENCH_PRO_PUBLIC_SOURCE_TEXT)
            results = await PublicBenchmarkEvalService(
                fetch_client, configs={SWE_BENCH_PRO_PUBLIC_EVAL_ID: disabled_config}
            ).sync_all(session, strict=True)
            eval_record = await session.get(Eval, SWE_BENCH_PRO_PUBLIC_EVAL_ID)
    finally:
        await engine.dispose()

    assert results[0].eval_id == SWE_BENCH_PRO_PUBLIC_EVAL_ID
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
                FakeFetchClient(SWE_BENCH_PRO_PUBLIC_SOURCE_TEXT),
                configs=PUBLIC_ONLY_CONFIGS,
            ).sync_all(session, strict=True)
            fetch_client = FakeFetchClient(SWE_BENCH_PRO_PUBLIC_SOURCE_TEXT)
            results = await PublicBenchmarkEvalService(
                fetch_client, configs={}
            ).sync_all(session, strict=True)
            eval_record = await session.get(Eval, SWE_BENCH_PRO_PUBLIC_EVAL_ID)
    finally:
        await engine.dispose()

    assert results[0].eval_id == SWE_BENCH_PRO_PUBLIC_EVAL_ID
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
                FakeFetchClient(SWE_BENCH_PRO_PUBLIC_SOURCE_TEXT),
                configs=PUBLIC_ONLY_CONFIGS,
            ).sync_all(session, strict=True)
            disabled_config = replace(
                PUBLIC_BENCHMARK_EVALS[SWE_BENCH_PRO_PUBLIC_EVAL_ID], enabled=False
            )
            await PublicBenchmarkEvalService(
                FakeFetchClient(SWE_BENCH_PRO_PUBLIC_SOURCE_TEXT),
                configs={SWE_BENCH_PRO_PUBLIC_EVAL_ID: disabled_config},
            ).sync_all(session, strict=True)
            results = await PublicBenchmarkEvalService(
                FakeFetchClient(SWE_BENCH_PRO_PUBLIC_SOURCE_TEXT),
                configs=PUBLIC_ONLY_CONFIGS,
            ).sync_all(session, strict=True)
            eval_record = await session.get(Eval, SWE_BENCH_PRO_PUBLIC_EVAL_ID)
    finally:
        await engine.dispose()

    assert results[0].eval_id == SWE_BENCH_PRO_PUBLIC_EVAL_ID
    assert results[0].skipped is False
    assert eval_record is not None
    assert eval_record.deleted_at is None


@pytest.mark.asyncio
async def test_public_benchmark_strict_sync_does_not_partially_apply_config() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    try:
        async with session_factory() as session:
            await PublicBenchmarkEvalService(
                FakeFetchClient(SWE_BENCH_PRO_PUBLIC_SOURCE_TEXT),
                configs=PUBLIC_ONLY_CONFIGS,
            ).sync_all(session, strict=True)
            disabled_config = replace(
                PUBLIC_BENCHMARK_EVALS[SWE_BENCH_PRO_PUBLIC_EVAL_ID], enabled=False
            )
            failing_config = replace(
                PUBLIC_BENCHMARK_EVALS[SWE_BENCH_PRO_PUBLIC_EVAL_ID],
                id="evl_public_failing_benchmark",
                enabled=True,
            )
            with pytest.raises(BenchmarkFetchError):
                await PublicBenchmarkEvalService(
                    FakeFetchClient(),
                    configs={
                        SWE_BENCH_PRO_PUBLIC_EVAL_ID: disabled_config,
                        failing_config.id: failing_config,
                    },
                ).sync_all(session, strict=True)
            eval_record = await session.get(Eval, SWE_BENCH_PRO_PUBLIC_EVAL_ID)
    finally:
        await engine.dispose()

    assert eval_record is not None
    assert eval_record.deleted_at is None
