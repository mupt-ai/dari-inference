from __future__ import annotations

from dataclasses import replace
import html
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
    HIL_EVAL_ID,
    MCP_ATLAS_EVAL_ID,
    PublicBenchmarkEvalService,
    SWE_BENCH_PRO_PRIVATE_EVAL_ID,
    SWE_BENCH_PRO_PUBLIC_EVAL_ID,
    SWE_ATLAS_QNA_EVAL_ID,
    SWE_ATLAS_REFACTORING_EVAL_ID,
    SWE_ATLAS_TW_EVAL_ID,
    VALS_CORP_FIN_V2_EVAL_ID,
    VALS_FINANCE_AGENT_V2_EVAL_ID,
    VALS_GPQA_EVAL_ID,
    VALS_LEGAL_BENCH_EVAL_ID,
    VALS_LIVE_CODE_BENCH_EVAL_ID,
    VALS_MEDCODE_EVAL_ID,
    VALS_MEDSCRIBE_EVAL_ID,
    VALS_MMLU_PRO_EVAL_ID,
    VALS_MMMU_PRO_EVAL_ID,
    VALS_MORTGAGE_TAX_EVAL_ID,
    VALS_SWE_BENCH_VERIFIED_EVAL_ID,
    VALS_TAX_EVAL_V2_EVAL_ID,
    VALS_TERMINAL_BENCH_2_1_EVAL_ID,
    VALS_VIBE_CODE_BENCH_EVAL_ID,
)
from agent_host.application.public_benchmark_evals.benchmarks.hil.extractor import (
    extract_results as extract_hil_results,
)
from agent_host.application.public_benchmark_evals.benchmarks.mcp_atlas.extractor import (
    extract_results as extract_mcp_atlas_results,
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
from agent_host.application.public_benchmark_evals.benchmarks.swe_atlas_qna.extractor import (
    extract_results as extract_swe_atlas_qna_results,
)
from agent_host.application.public_benchmark_evals.benchmarks.swe_atlas_refactoring.extractor import (
    extract_results as extract_swe_atlas_refactoring_results,
)
from agent_host.application.public_benchmark_evals.benchmarks.swe_atlas_tw.extractor import (
    extract_results as extract_swe_atlas_tw_results,
)
from agent_host.application.public_benchmark_evals.benchmarks.vals_ai.extractor import (
    extract_results as extract_vals_ai_results,
)
from agent_host.application.public_benchmark_evals.service import (
    BenchmarkFetchError,
    BenchmarkSyncError,
    BenchmarkSourceTooLargeError,
)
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
SWE_ATLAS_REFACTORING_ENTRIES = [
    {
        "model": "Opus 4.8 (Claude Code)\\n",
        "rank": 1,
        "score": 46.67,
        "company": "anthropic",
        "createdAt": "2026-06-08T20:55:29.000Z",
    },
    {
        "model": "GPT-5.5 (Codex) xHigh",
        "rank": 1,
        "score": 44.79,
        "company": "openai",
        "createdAt": "2026-05-06T01:44:12.000Z",
    },
    {
        "model": "Sonnet-4.6 (Claude Code)",
        "rank": 7,
        "score": 32.21,
        "company": "anthropic",
        "createdAt": "2026-05-06T01:44:41.000Z",
    },
    {
        "model": "GPT 5.4 (Codex) xHigh",
        "rank": 1,
        "score": 44.29,
        "company": "openai",
        "createdAt": "2026-05-06T01:44:16.000Z",
    },
    {
        "model": "Gemini-3.1-Pro (Gemini CLI)",
        "rank": 7,
        "score": 33.81,
        "company": "google",
        "createdAt": "2026-05-06T01:44:38.000Z",
    },
]
SWE_ATLAS_TW_ENTRIES = [
    {
        "model": "Opus 4.8 (Claude Code)",
        "rank": 1,
        "score": 45.56,
        "company": "anthropic",
        "createdAt": "2026-06-08T20:53:39.000Z",
    },
    {
        "model": "GPT-5.5 (Codex) xHigh",
        "rank": 1,
        "score": 42.59,
        "company": "openai",
        "createdAt": "2026-05-07T16:02:36.000Z",
    },
    {
        "model": "Sonnet-4.6 (Claude Code)",
        "rank": 8,
        "score": 31.76,
        "company": "anthropic",
        "createdAt": "2026-03-26T18:24:57.000Z",
    },
    {
        "model": "Gemini-3.1-Pro (Mini-SWE)",
        "rank": 8,
        "score": 29.84,
        "company": "google",
        "createdAt": "2026-03-26T18:24:57.000Z",
    },
]
SWE_ATLAS_QNA_ENTRIES = [
    {
        "model": "Opus 4.8 (Claude Code)",
        "rank": 1,
        "score": 48.79,
        "company": "anthropic",
        "createdAt": "2026-06-08T20:50:16.000Z",
    },
    {
        "model": "GPT 5.5 (Codex) xHigh",
        "rank": 1,
        "score": 45.43,
        "company": "openai",
        "createdAt": "2026-05-07T15:50:31.000Z",
    },
    {
        "model": "Sonnet 4.6 (Claude Code)",
        "rank": 3,
        "score": 31.2,
        "company": "anthropic",
        "createdAt": "2026-02-25T16:03:18.000Z",
    },
    {
        "model": "Gemini 3.1 Pro (Mini-SWE-Agent)",
        "rank": 11,
        "score": 13.5,
        "company": "google",
        "createdAt": "2026-02-25T16:03:18.000Z",
    },
]
HIL_ENTRIES = [
    {
        "model": "GPT-5.5",
        "rank": 1,
        "score": 29.1,
        "company": "openai",
        "createdAt": "2026-04-29T23:26:37.000Z",
    },
    {
        "model": "Claude Opus 4.8",
        "rank": 1,
        "score": 22.33,
        "company": "anthropic",
        "createdAt": "2026-05-30T00:23:29.000Z",
    },
    {
        "model": "Gemini 3.1 Pro ",
        "rank": 1,
        "score": 20.33,
        "company": "google",
        "createdAt": "2026-04-16T15:15:12.000Z",
    },
    {
        "model": "kimi-k2.6",
        "rank": 7,
        "score": 14.67,
        "company": "moonshot",
        "createdAt": "2026-04-29T23:28:44.000Z",
    },
    {
        "model": "Gemini 3.5 Flash",
        "rank": 7,
        "score": 14.33,
        "company": "google",
        "createdAt": "2026-05-30T00:29:42.000Z",
    },
]
MCP_ATLAS_ENTRIES = [
    {
        "model": "gemini-3.5-flash (high)",
        "rank": 1,
        "score": 83.6,
        "company": "google",
        "createdAt": "2026-05-19T18:56:30.000Z",
    },
    {
        "model": "claude-opus-4-8 (max)",
        "rank": 1,
        "score": 82.2,
        "company": "anthropic",
        "createdAt": "2026-05-28T17:37:01.000Z",
    },
    {
        "model": "gemini-3.1-pro-preview (high)",
        "rank": 3,
        "score": 78.2,
        "company": "google",
        "createdAt": "2025-11-24T18:59:59.000Z",
    },
    {
        "model": "gpt-5.5 (xhigh)",
        "rank": 5,
        "score": 75.3,
        "company": "openai",
        "createdAt": "2026-04-28T17:25:29.000Z",
    },
    {
        "model": "gpt-5.4-mini (xhigh)",
        "rank": 16,
        "score": 56.7,
        "company": "openai",
        "createdAt": "2025-09-10T15:38:26.000Z",
    },
    {
        "model": "claude-sonnet-4-6",
        "rank": 10,
        "score": 69.5,
        "company": "anthropic",
        "createdAt": "2025-11-06T22:29:16.000Z",
    },
    {
        "model": "claude-sonnet-4-5 (thinking)",
        "rank": 15,
        "score": 59.5,
        "company": "anthropic",
        "createdAt": "2025-12-16T18:09:14.000Z",
    },
    {
        "model": "claude-haiku-4-5",
        "rank": 22,
        "score": 40.2,
        "company": "anthropic",
        "createdAt": "2025-09-10T15:38:26.000Z",
    },
    {
        "model": "o3-pro",
        "rank": 21,
        "score": 44.5,
        "company": "openai",
        "createdAt": "2025-09-10T15:38:26.000Z",
    },
]


def _scale_source_text(entries: list[dict[str, object]]) -> str:
    return (
        'self.__next_f.push([1,"\\"entries\\":'
        + json.dumps(entries).replace('"', '\\"')
        + ',\\"colorConfig\\":[]"])'
    )


def _vals_source_text(rows: dict[str, float], updated: str = "2026-06-09") -> str:
    overall_rows = {
        model: [0, {"accuracy": [0, score], "provider": [0, "test"]}]
        for model, score in rows.items()
    }
    props = {
        "benchmarkView": [
            0,
            {
                "default": [
                    0,
                    {
                        "metadata": [0, {"updated": [0, updated]}],
                        "tasks": [0, {"overall": [0, overall_rows]}],
                    },
                ],
            },
        ],
    }
    escaped_props = html.escape(json.dumps(props), quote=True)
    return (
        '<astro-island component-url="/_astro/BenchmarkView.js" props="'
        + escaped_props
        + '"></astro-island>'
    )


SWE_BENCH_PRO_PUBLIC_SOURCE_TEXT = _scale_source_text(SWE_BENCH_PRO_PUBLIC_ENTRIES)
SWE_BENCH_PRO_PRIVATE_SOURCE_TEXT = _scale_source_text(SWE_BENCH_PRO_PRIVATE_ENTRIES)
SWE_ATLAS_REFACTORING_SOURCE_TEXT = _scale_source_text(SWE_ATLAS_REFACTORING_ENTRIES)
SWE_ATLAS_TW_SOURCE_TEXT = _scale_source_text(SWE_ATLAS_TW_ENTRIES)
SWE_ATLAS_QNA_SOURCE_TEXT = _scale_source_text(SWE_ATLAS_QNA_ENTRIES)
HIL_SOURCE_TEXT = _scale_source_text(HIL_ENTRIES)
MCP_ATLAS_SOURCE_TEXT = _scale_source_text(MCP_ATLAS_ENTRIES)
VALS_SOURCE_TEXT = _vals_source_text(
    {
        "openai/gpt-5.5": 91.1,
        "openai/gpt-5.5-pro": 99.0,
        "openai/gpt-4.1-mini-2025-04-14": 42.0,
        "openai/o4-mini-2025-04-16": 55.0,
        "google/gemini-2.5-pro-exp-03-25": 66.0,
        "google/gemini-2.5-pro": 67.0,
        "anthropic/claude-haiku-4-5-20251001-thinking": 44.5,
    }
)
PUBLIC_ONLY_CONFIGS = {
    SWE_BENCH_PRO_PUBLIC_EVAL_ID: PUBLIC_BENCHMARK_EVALS[SWE_BENCH_PRO_PUBLIC_EVAL_ID]
}
PRIVATE_ONLY_CONFIGS = {
    SWE_BENCH_PRO_PRIVATE_EVAL_ID: PUBLIC_BENCHMARK_EVALS[SWE_BENCH_PRO_PRIVATE_EVAL_ID]
}
SCALE_SOURCE_BY_URL = {
    PUBLIC_BENCHMARK_EVALS[HIL_EVAL_ID].source_url: HIL_SOURCE_TEXT,
    PUBLIC_BENCHMARK_EVALS[MCP_ATLAS_EVAL_ID].source_url: MCP_ATLAS_SOURCE_TEXT,
    PUBLIC_BENCHMARK_EVALS[SWE_BENCH_PRO_PRIVATE_EVAL_ID].source_url: (
        SWE_BENCH_PRO_PRIVATE_SOURCE_TEXT
    ),
    PUBLIC_BENCHMARK_EVALS[SWE_BENCH_PRO_PUBLIC_EVAL_ID].source_url: (
        SWE_BENCH_PRO_PUBLIC_SOURCE_TEXT
    ),
    PUBLIC_BENCHMARK_EVALS[SWE_ATLAS_QNA_EVAL_ID].source_url: (
        SWE_ATLAS_QNA_SOURCE_TEXT
    ),
    PUBLIC_BENCHMARK_EVALS[SWE_ATLAS_REFACTORING_EVAL_ID].source_url: (
        SWE_ATLAS_REFACTORING_SOURCE_TEXT
    ),
    PUBLIC_BENCHMARK_EVALS[SWE_ATLAS_TW_EVAL_ID].source_url: SWE_ATLAS_TW_SOURCE_TEXT,
}
VALS_EVAL_IDS = (
    VALS_CORP_FIN_V2_EVAL_ID,
    VALS_FINANCE_AGENT_V2_EVAL_ID,
    VALS_GPQA_EVAL_ID,
    VALS_LEGAL_BENCH_EVAL_ID,
    VALS_LIVE_CODE_BENCH_EVAL_ID,
    VALS_MEDCODE_EVAL_ID,
    VALS_MEDSCRIBE_EVAL_ID,
    VALS_MMLU_PRO_EVAL_ID,
    VALS_MMMU_PRO_EVAL_ID,
    VALS_MORTGAGE_TAX_EVAL_ID,
    VALS_SWE_BENCH_VERIFIED_EVAL_ID,
    VALS_TAX_EVAL_V2_EVAL_ID,
    VALS_TERMINAL_BENCH_2_1_EVAL_ID,
    VALS_VIBE_CODE_BENCH_EVAL_ID,
)
PUBLIC_SOURCE_BY_URL = {
    **SCALE_SOURCE_BY_URL,
    **{
        PUBLIC_BENCHMARK_EVALS[eval_id].source_url: VALS_SOURCE_TEXT
        for eval_id in VALS_EVAL_IDS
    },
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


def test_swe_atlas_refactoring_extractor_uses_only_reviewed_aliases() -> None:
    results = extract_swe_atlas_refactoring_results(SWE_ATLAS_REFACTORING_SOURCE_TEXT)

    by_model = {result.model_id: result for result in results}
    assert by_model["openai/gpt-5.5"].score == 44.79
    assert by_model["anthropic/claude-opus-4-8"].score == 46.67
    assert by_model["anthropic/claude-sonnet-4-6"].score == 32.21
    assert by_model["openrouter/google/gemini-3.1-pro-preview"].score == 33.81
    assert "openai/gpt-5.4-mini" not in by_model


def test_swe_atlas_tw_extractor_uses_only_reviewed_aliases() -> None:
    results = extract_swe_atlas_tw_results(SWE_ATLAS_TW_SOURCE_TEXT)

    by_model = {result.model_id: result for result in results}
    assert by_model["openai/gpt-5.5"].score == 42.59
    assert by_model["anthropic/claude-opus-4-8"].score == 45.56
    assert by_model["anthropic/claude-sonnet-4-6"].score == 31.76
    assert by_model["openrouter/google/gemini-3.1-pro-preview"].score == 29.84
    assert "openai/gpt-5.4-mini" not in by_model


def test_swe_atlas_qna_extractor_uses_only_reviewed_aliases() -> None:
    results = extract_swe_atlas_qna_results(SWE_ATLAS_QNA_SOURCE_TEXT)

    by_model = {result.model_id: result for result in results}
    assert by_model["openai/gpt-5.5"].score == 45.43
    assert by_model["anthropic/claude-opus-4-8"].score == 48.79
    assert by_model["anthropic/claude-sonnet-4-6"].score == 31.2
    assert by_model["openrouter/google/gemini-3.1-pro-preview"].score == 13.5
    assert "openai/gpt-5.4-mini" not in by_model


def test_hil_extractor_uses_only_reviewed_aliases() -> None:
    results = extract_hil_results(HIL_SOURCE_TEXT)

    by_model = {result.model_id: result for result in results}
    assert by_model["openai/gpt-5.5"].score == 29.1
    assert by_model["anthropic/claude-opus-4-8"].score == 22.33
    assert by_model["openrouter/google/gemini-3.1-pro-preview"].score == 20.33
    assert by_model["openrouter/google/gemini-3.5-flash"].score == 14.33
    assert by_model["openrouter/moonshotai/kimi-k2.6"].score == 14.67
    assert "openai/gpt-5.4-mini" not in by_model


def test_mcp_atlas_extractor_uses_only_reviewed_aliases() -> None:
    results = extract_mcp_atlas_results(MCP_ATLAS_SOURCE_TEXT)

    by_model = {result.model_id: result for result in results}
    assert by_model["openai/gpt-5.5"].score == 75.3
    assert by_model["openai/gpt-5.4-mini"].score == 56.7
    assert by_model["anthropic/claude-opus-4-8"].score == 82.2
    assert by_model["anthropic/claude-sonnet-4-6"].score == 69.5
    assert by_model["anthropic/claude-sonnet-4-5"].score == 59.5
    assert by_model["anthropic/claude-haiku-4-5"].score == 40.2
    assert by_model["openrouter/google/gemini-3.1-pro-preview"].score == 78.2
    assert by_model["openrouter/google/gemini-3.5-flash"].score == 83.6
    assert "openai/o3" not in by_model


def test_vals_ai_extractor_uses_only_reviewed_aliases() -> None:
    results = extract_vals_ai_results(VALS_SOURCE_TEXT)

    by_model = {result.model_id: result for result in results}
    assert by_model["openai/gpt-5.5"].score == 91.1
    assert by_model["openai/gpt-4.1-mini"].score == 42.0
    assert by_model["openai/o4-mini"].score == 55.0
    assert by_model["anthropic/claude-haiku-4-5"].score == 44.5
    assert by_model["openrouter/google/gemini-2.5-pro"].score == 67.0
    assert by_model["openrouter/google/gemini-2.5-pro"].row_name == (
        "google/gemini-2.5-pro"
    )
    assert by_model["openrouter/google/gemini-2.5-pro"].date == "2026-06-09"
    assert "openai/gpt-5.5-pro" not in by_model
    assert "openai/gpt-5.4-mini" not in by_model


@pytest.mark.asyncio
async def test_public_benchmark_service_syncs_global_eval_scores() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    fetch_client = FakeFetchClient(PUBLIC_SOURCE_BY_URL)
    service = PublicBenchmarkEvalService(fetch_client)
    try:
        async with session_factory() as session:
            results = await service.sync_all(session, strict=True)
            hil_eval = await session.get(Eval, HIL_EVAL_ID)
            mcp_eval = await session.get(Eval, MCP_ATLAS_EVAL_ID)
            public_eval = await session.get(Eval, SWE_BENCH_PRO_PUBLIC_EVAL_ID)
            private_eval = await session.get(Eval, SWE_BENCH_PRO_PRIVATE_EVAL_ID)
            qna_eval = await session.get(Eval, SWE_ATLAS_QNA_EVAL_ID)
            refactoring_eval = await session.get(Eval, SWE_ATLAS_REFACTORING_EVAL_ID)
            tw_eval = await session.get(Eval, SWE_ATLAS_TW_EVAL_ID)
            vals_eval = await session.get(Eval, VALS_LIVE_CODE_BENCH_EVAL_ID)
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
    assert by_result[HIL_EVAL_ID].score_count == 5
    assert by_result[MCP_ATLAS_EVAL_ID].score_count == 8
    assert by_result[SWE_BENCH_PRO_PRIVATE_EVAL_ID].score_count == 1
    assert by_result[SWE_BENCH_PRO_PUBLIC_EVAL_ID].score_count == 3
    assert by_result[SWE_ATLAS_QNA_EVAL_ID].score_count == 4
    assert by_result[SWE_ATLAS_REFACTORING_EVAL_ID].score_count == 4
    assert by_result[SWE_ATLAS_TW_EVAL_ID].score_count == 4
    for eval_id in VALS_EVAL_IDS:
        assert by_result[eval_id].score_count == 5
    assert fetch_client.calls == len(PUBLIC_BENCHMARK_EVALS)
    eval_records = [
        hil_eval,
        mcp_eval,
        private_eval,
        public_eval,
        qna_eval,
        refactoring_eval,
        tw_eval,
        vals_eval,
    ]
    assert all(record is not None for record in eval_records)
    assert all(record.visibility == "global" for record in eval_records if record)
    assert all(
        record.source_kind == "dari_curated" for record in eval_records if record
    )
    assert public_eval.name == PUBLIC_BENCHMARK_EVALS[SWE_BENCH_PRO_PUBLIC_EVAL_ID].name
    assert (
        private_eval.name == PUBLIC_BENCHMARK_EVALS[SWE_BENCH_PRO_PRIVATE_EVAL_ID].name
    )
    by_eval = {
        eval_id: [score for score in scores if score.eval_id == eval_id]
        for eval_id in (
            HIL_EVAL_ID,
            MCP_ATLAS_EVAL_ID,
            VALS_LIVE_CODE_BENCH_EVAL_ID,
            SWE_BENCH_PRO_PRIVATE_EVAL_ID,
            SWE_BENCH_PRO_PUBLIC_EVAL_ID,
            SWE_ATLAS_QNA_EVAL_ID,
            SWE_ATLAS_REFACTORING_EVAL_ID,
            SWE_ATLAS_TW_EVAL_ID,
        )
    }
    assert [score.model_id for score in by_eval[SWE_BENCH_PRO_PUBLIC_EVAL_ID]] == [
        "anthropic/claude-haiku-4-5",
        "anthropic/claude-sonnet-4-5",
        "openrouter/google/gemini-3.1-pro-preview",
    ]
    assert [score.model_id for score in by_eval[SWE_BENCH_PRO_PRIVATE_EVAL_ID]] == [
        "openrouter/google/gemini-3.1-pro-preview"
    ]
    assert [score.model_id for score in by_eval[SWE_ATLAS_REFACTORING_EVAL_ID]] == [
        "anthropic/claude-opus-4-8",
        "anthropic/claude-sonnet-4-6",
        "openai/gpt-5.5",
        "openrouter/google/gemini-3.1-pro-preview",
    ]
    assert [score.model_id for score in by_eval[MCP_ATLAS_EVAL_ID]] == [
        "anthropic/claude-haiku-4-5",
        "anthropic/claude-opus-4-8",
        "anthropic/claude-sonnet-4-5",
        "anthropic/claude-sonnet-4-6",
        "openai/gpt-5.4-mini",
        "openai/gpt-5.5",
        "openrouter/google/gemini-3.1-pro-preview",
        "openrouter/google/gemini-3.5-flash",
    ]
    assert [score.model_id for score in by_eval[VALS_LIVE_CODE_BENCH_EVAL_ID]] == [
        "anthropic/claude-haiku-4-5",
        "openai/gpt-4.1-mini",
        "openai/gpt-5.5",
        "openai/o4-mini",
        "openrouter/google/gemini-2.5-pro",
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
    assert results[0].error == "fetch_failed"


@pytest.mark.asyncio
async def test_public_benchmark_service_sanitizes_size_limit_errors() -> None:
    class OversizedFetchClient:
        async def fetch_text(
            self, url: str, *, max_bytes: int, timeout_seconds: float
        ) -> str:
            raise BenchmarkSourceTooLargeError("raw upstream body was too large")

    service = PublicBenchmarkEvalService(
        OversizedFetchClient(), configs=PUBLIC_ONLY_CONFIGS
    )
    engine, session_factory = await _build_sqlite_engine_and_factory()
    try:
        async with session_factory() as session:
            results = await service.sync_all(session)
    finally:
        await engine.dispose()

    assert results[0].skipped is True
    assert results[0].error == "source_too_large"


@pytest.mark.asyncio
async def test_public_benchmark_service_skips_malformed_extraction() -> None:
    source_text = (
        'self.__next_f.push([1,"\\"entries\\":'
        + json.dumps([{"model": "unmapped-model", "score": 1}]).replace('"', '\\"')
        + ',\\"colorConfig\\":[]"])'
    )
    service = PublicBenchmarkEvalService(
        FakeFetchClient(source_text), configs=PUBLIC_ONLY_CONFIGS
    )
    engine, session_factory = await _build_sqlite_engine_and_factory()
    try:
        async with session_factory() as session:
            results = await service.sync_all(session)
    finally:
        await engine.dispose()

    assert results[0].skipped is True
    assert results[0].error == "sync_failed"


@pytest.mark.asyncio
async def test_public_benchmark_strict_sync_fails_on_malformed_extraction() -> None:
    source_text = (
        'self.__next_f.push([1,"\\"entries\\":'
        + json.dumps([{"model": "unmapped-model", "score": 1}]).replace('"', '\\"')
        + ',\\"colorConfig\\":[]"])'
    )
    service = PublicBenchmarkEvalService(
        FakeFetchClient(source_text), configs=PUBLIC_ONLY_CONFIGS
    )
    engine, session_factory = await _build_sqlite_engine_and_factory()
    try:
        async with session_factory() as session:
            with pytest.raises(BenchmarkSyncError, match="produced no mapped"):
                await service.sync_all(session, strict=True)
    finally:
        await engine.dispose()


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
