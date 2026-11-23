from __future__ import annotations

import html
import json
from dataclasses import replace
from typing import ClassVar, Self

import httpx
import pytest
from agent_host.db import Eval, EvalScore, metadata
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from dari_benchmark_sync import (
    AA_APEX_AGENTS_EVAL_ID,
    AA_CRITPT_EVAL_ID,
    AA_GDPVAL_EVAL_ID,
    AA_HLE_EVAL_ID,
    AA_IFBENCH_EVAL_ID,
    AA_INTELLIGENCE_INDEX_EVAL_ID,
    AA_ITBENCH_EVAL_ID,
    AA_LONG_CONTEXT_REASONING_EVAL_ID,
    AA_OMNISCIENCE_EVAL_ID,
    AA_SCICODE_EVAL_ID,
    AA_TAU2_TELECOM_EVAL_ID,
    AA_TERMINALBENCH_HARD_EVAL_ID,
    DESIGNARENA_3D_DESIGN_EVAL_ID,
    DESIGNARENA_ASCII_EVAL_ID,
    DESIGNARENA_CODE_OVERALL_EVAL_ID,
    DESIGNARENA_DATA_VIZ_EVAL_ID,
    DESIGNARENA_GAME_DEV_EVAL_ID,
    DESIGNARENA_SVG_EVAL_ID,
    DESIGNARENA_UI_COMPONENTS_EVAL_ID,
    DESIGNARENA_WEBSITE_EVAL_ID,
    HIL_EVAL_ID,
    MCP_ATLAS_EVAL_ID,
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
    PublicBenchmarkAlias,
    PublicBenchmarkEvalService,
    PublicBenchmarkFetchRequest,
)
from dari_benchmark_sync import (
    service as benchmark_service,
)
from dari_benchmark_sync.benchmarks.artificial_analysis.extractor import (
    CRITPT_SPEC,
    MODEL_PAGE_URL,
    extract_artificial_analysis_results,
    extract_critpt_results,
    extract_gdpval_results,
    extract_intelligence_index_results,
    extract_itbench_results,
    extract_omniscience_results,
    load_model_pages,
)
from dari_benchmark_sync.benchmarks.designarena.extractor import (
    extract_designarena_results,
)
from dari_benchmark_sync.benchmarks.registry import (
    PUBLIC_BENCHMARK_EVALS,
)
from dari_benchmark_sync.benchmarks.scale_ai import (
    extractor as scale_ai_extractor,
)
from dari_benchmark_sync.benchmarks.scale_ai.extractor import (
    extract_scale_leaderboard_results,
)
from dari_benchmark_sync.benchmarks.selfbench.extractor import (
    extract_selfbench_results,
)
from dari_benchmark_sync.benchmarks.vals_ai import (
    extractor as vals_ai_extractor,
)
from dari_benchmark_sync.benchmarks.vals_ai.extractor import (
    extract_vals_ai_results,
    vals_ai_benchmark_view_url,
)
from dari_benchmark_sync.model_mappings import (
    load_model_mapping_index,
    resolve_model_mapping,
)
from dari_benchmark_sync.service import (
    BenchmarkFetchError,
    BenchmarkSourceNotFoundError,
    BenchmarkSourceTooLargeError,
    BenchmarkSyncError,
    HttpxBenchmarkFetchClient,
)
from dari_benchmark_sync.types import (
    PublicBenchmarkExtraction,
    PublicBenchmarkResult,
)


def _alias_mapping(
    aliases: dict[str, tuple[str | tuple[str, str | None], ...]],
    *,
    thinking_level: str | None = "medium",
) -> dict[str, tuple[PublicBenchmarkAlias, ...]]:
    return {
        slug: tuple(
            PublicBenchmarkAlias(
                entry if isinstance(entry, str) else entry[0],
                thinking_level if isinstance(entry, str) else entry[1],
            )
            for entry in upstream_labels
        )
        for slug, upstream_labels in aliases.items()
    }


AA_TEST_ALIASES = _alias_mapping(
    {
        "openai/gpt-5.5-pro": ("gpt-5-5-pro",),
        "openai/gpt-5.6-sol": (
            "gpt-5-6-sol",
            ("gpt-5-6-sol-high", "high"),
            ("gpt-5-6-sol-low", "low"),
            ("gpt-5-6-sol-non-reasoning", "off"),
        ),
        "openai/gpt-4.1-mini": ("gpt-4-1-mini",),
        "openai/o3": ("o3",),
        "openai/o4-mini": (("o4-mini-high", "high"), "o4-mini"),
        "openai/gpt-5.4-mini": (
            "gpt-5-4-mini",
            ("gpt-5-4-mini-non-reasoning", "off"),
        ),
        "anthropic/claude-fable-5": ("claude-fable-5",),
        "anthropic/claude-sonnet-4-6": (
            ("claude-sonnet-4-6-adaptive", "high"),
            "claude-sonnet-4-6",
        ),
    }
)
VALS_TEST_ALIASES = _alias_mapping(
    {
        "openai/gpt-5.6-sol": (("openai/gpt-5.6-sol", None),),
        "openai/gpt-4.1-mini": (("openai/gpt-4.1-mini-2025-04-14", "off"),),
        "openai/o4-mini": ("openai/o4-mini-2025-04-16",),
        "anthropic/claude-fable-5": ("anthropic/claude-fable-5",),
    }
)
HIL_TEST_ALIASES = _alias_mapping(
    {
        "openai/gpt-5.5": (("GPT-5.5", "medium"),),
        "openai/gpt-5.6-sol": (("GPT 5.6 Sol (SWE-agent)", "medium"),),
        "anthropic/claude-fable-5": (("Claude Fable 5 (SWE-agent)", "high"),),
        "zai-org/GLM-5.2": (("GLM 5.2 (SWE-agent)", "max"),),
    }
)
SWE_ATLAS_REFACTORING_ENTRIES = [
    {
        "model": "Fable-5 (Claude Code) xHigh",
        "rank": 1,
        "score": 49.2,
        "company": "anthropic",
        "createdAt": "2026-07-15T19:04:43.000Z",
    },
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
        "model": "GPT-5.6-Sol (Codex) xHigh*",
        "rank": 1,
        "score": 50.4,
        "company": "openai",
        "createdAt": "2026-07-15T19:04:43.000Z",
    },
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
HIL_ENTRIES = [
    {
        "model": "GPT-5.5",
        "rank": 1,
        "score": 29.1,
        "company": "openai",
        "createdAt": "2026-04-29T23:26:37.000Z",
    },
    {
        "model": "Claude Fable 5 (SWE-agent)",
        "rank": 1,
        "score": 56.33,
        "confidenceInterval_upper": 5.5,
        "company": "anthropic",
        "createdAt": "2026-07-20T20:29:06.000Z",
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
        "model": "GPT 5.6 Sol (SWE-agent)",
        "rank": 2,
        "score": 32.33,
        "confidenceInterval_upper": 5.49,
        "company": "openai",
        "createdAt": "2026-07-20T20:29:06.000Z",
    },
    {
        "model": "GLM 5.2 (SWE-agent)",
        "rank": 2,
        "score": 43.67,
        "confidenceInterval_upper": 5.65,
        "company": "zai",
        "createdAt": "2026-07-20T20:29:06.000Z",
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
        "model": "GPT 5.6 Sol (mcp-atlas)",
        "rank": 2,
        "score": 81.8,
        "confidenceInterval_upper": 2.4,
        "company": "openai",
        "isNew": True,
        "new": True,
        "createdAt": "2026-07-15T19:04:43.000Z",
    },
    {
        "model": "Claude Fable 5 (mcp-atlas)",
        "rank": 6,
        "score": 74.8,
        "company": "anthropic",
        "createdAt": "2026-07-13T17:25:29.000Z",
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


def _vals_source_text(rows: dict[str, object], updated: str = "2026-06-09") -> str:
    overall_rows: dict[str, object] = {}
    for model, value in rows.items():
        row = value if isinstance(value, dict) else {"accuracy": value}
        overall_rows[model] = {"provider": "test", **row}
    return json.dumps(
        {"metadata": {"updated": updated}, "tasks": {"overall": overall_rows}}
    )


def _vals_page_text(benchmark_view_url: str) -> str:
    props = {
        "benchmarkViewUrl": [0, benchmark_view_url],
        "benchmarkName": [0, "Test"],
    }
    return (
        '<astro-island component-url="/_astro/ScatterGraph.js" props="'
        + html.escape(json.dumps({"benchmarkView": [0, {}]}), quote=True)
        + '"></astro-island><astro-island'
        ' component-url="/_astro/BenchmarkViewLoader.js" props="'
        + html.escape(json.dumps(props), quote=True)
        + '"></astro-island>'
    )


def _aa_model(
    *,
    alias: str,
    name: str,
    fields: dict[str, object],
) -> dict[str, object]:
    return {"id": f"id-{alias}", "slug": alias, "shortName": name, **fields}


def _aa_source_text(models: list[dict[str, object]]) -> str:
    # Model pages keep their scorecards under `initialModels`, beside entries
    # that are not records, and also embed a leaderboard projection under
    # `models` whose rows carry no id.
    projection = [{"slug": model["slug"], "critpt": 0.5} for model in models]
    rows = ["$e:props:children:0:props:currentModel", *models]
    payload = (
        '39:["$","$L3a",null,{"models":'
        + json.dumps(projection, separators=(",", ":"))
        + '}]\n3a:["$","$L3b",null,{"initialModels":'
        + json.dumps(rows, separators=(",", ":"))
        + "}]\n"
    )
    # Next.js splits one record across flight chunks.
    middle = len(payload) // 2
    return "".join(
        f"<script>self.__next_f.push([1,{json.dumps(chunk)}])</script>"
        for chunk in (payload[:middle], payload[middle:])
    )


SWE_ATLAS_REFACTORING_SOURCE_TEXT = _scale_source_text(SWE_ATLAS_REFACTORING_ENTRIES)
SWE_ATLAS_TW_SOURCE_TEXT = _scale_source_text(SWE_ATLAS_TW_ENTRIES)
HIL_SOURCE_TEXT = _scale_source_text(HIL_ENTRIES)
MCP_ATLAS_SOURCE_TEXT = _scale_source_text(MCP_ATLAS_ENTRIES)
VALS_SOURCE_TEXT = _vals_source_text(
    {
        "openai/gpt-5.6-sol": {
            "accuracy": 91.1,
            "reasoning_effort": "xhigh",
            "cost_per_test": 0.0123,
        },
        "openai/gpt-5.5-pro": 99.0,
        "openai/gpt-4.1-mini-2025-04-14": {
            "accuracy": 42.0,
            "reasoning_effort": "high",
        },
        "openai/o4-mini-2025-04-16": 55.0,
        "google/gemini-2.5-pro-exp-03-25": 66.0,
        "google/gemini-2.5-pro": 67.0,
        "anthropic/claude-haiku-4-5-20251001-thinking": {
            "accuracy": 44.5,
            "reasoning": True,
        },
    }
)
AA_SOURCE_TEXT = _aa_source_text(
    [
        _aa_model(
            alias="gpt-5-5-pro",
            name="GPT-5.5 Pro (xhigh)",
            fields={
                "apexAgents": 0.22,
                "critpt": 0.305714285714286,
                "hle": 0.48,
                "ifbench": 0.72,
                "intelligenceIndex": None,
                "lcr": 0.66,
                "gdpval": 1810.5,
                "omniscience": 30.5,
                "scicode": 0.5,
                "tau2": 0.42,
                "terminalbenchHard": 0.51,
            },
        ),
        _aa_model(
            alias="gpt-5-6-sol",
            name="GPT-5.6 Sol (max)",
            fields={
                "apexAgents": 0.21,
                "critpt": 0.271428571428571,
                "intelligenceIndexEvaluations": [
                    {"slug": "critpt", "costPerTask": 0.0456},
                    {"slug": "scicode", "costPerTask": None},
                ],
                "hle": 0.45,
                "ifbench": 0.7,
                "intelligenceIndex": 61.25,
                "lcr": 0.64,
                "gdpval": 1769.29,
                "omniscience": 20.0666666666667,
                "scicode": 0.49,
                "tau2": 0.41,
                "terminalbenchHard": 0.5,
            },
        ),
        _aa_model(
            alias="gpt-4-1-mini",
            name="GPT-4.1 mini",
            fields={
                "apexAgents": 0.1,
                "critpt": 0,
                "hle": 0.15,
                "ifbench": 0.3,
                "intelligenceIndex": 35.0,
                "lcr": 0.25,
                "gdpval": 618.922,
                "omniscience": -50.1333333333333,
                "scicode": 0.2,
                "tau2": 0.3,
                "terminalbenchHard": 0.18,
            },
        ),
        _aa_model(
            alias="o4-mini-high",
            name="o4-mini (high)",
            fields={
                "apexAgents": 0.11,
                "critpt": None,
                "hle": 0.2,
                "ifbench": 0.4,
                "lcr": 0.33,
                "scicode": 0.24,
                "tau2": 0.31,
                "terminalbenchHard": 0.22,
            },
        ),
        _aa_model(alias="o4-mini", name="o4-mini", fields={"critpt": 0.01, "lcr": 0.2}),
        _aa_model(
            alias="claude-sonnet-4-6-adaptive",
            name="Claude Sonnet 4.6 (max)",
            fields={"itbenchSre": 0.466572504708098},
        ),
        _aa_model(
            alias="claude-fable-5",
            name="Claude Fable 5",
            fields={"itbenchSre": 0.466572504708098, "gdpval": 1932.47},
        ),
    ]
)
DESIGNARENA_ENTRIES = [
    {
        "modelId": "claude-opus-5",
        "wins": 297,
        "losses": 150,
        "battles": 447,
        "winRate": 66.4,
        "elo": 1401,
        "btStdErr": None,
        "avgGenerationTimeMs": 410200,
    },
    {
        "modelId": "gpt-5.6-sol",
        "wins": 370,
        "losses": 221,
        "battles": 591,
        "winRate": 62.6,
        "elo": 1368,
        "btStdErr": None,
        "avgGenerationTimeMs": 320100,
    },
    {
        "modelId": "claude-fable-5",
        "wins": 357,
        "losses": 225,
        "battles": 582,
        "winRate": 61.3,
        "elo": 1349,
        "btStdErr": None,
        "avgGenerationTimeMs": 520300,
    },
    {
        "modelId": "claude-sonnet-4-6",
        "wins": 1102,
        "losses": 720,
        "battles": 1822,
        "winRate": 60.5,
        "elo": 1309,
        "btStdErr": None,
        "avgGenerationTimeMs": 180000,
    },
    {
        "modelId": "yoda",
        "wins": 300,
        "losses": 254,
        "battles": 554,
        "winRate": 54.1,
        "elo": 1326,
        "btStdErr": None,
        "avgGenerationTimeMs": 250000,
    },
]


def _designarena_source_text(entries: list[dict[str, object]]) -> str:
    return json.dumps(
        {
            "success": True,
            "arenaType": "models",
            "category": "uicomponent",
            "metadata": {"lastUpdateTime": "2026-08-01T16:06:00Z", "totalVotes": 74127},
            "data": entries,
        }
    )


DESIGNARENA_SOURCE_TEXT = _designarena_source_text(DESIGNARENA_ENTRIES)

DESIGNARENA_TEST_ALIASES = _alias_mapping(
    {
        "anthropic/claude-opus-5": (("claude-opus-5", "high"),),
        "openai/gpt-5.6-sol": (("gpt-5.6-sol", "medium"),),
        "anthropic/claude-fable-5": (("claude-fable-5", "high"),),
    }
)

DESIGNARENA_EVAL_IDS = (
    DESIGNARENA_UI_COMPONENTS_EVAL_ID,
    DESIGNARENA_WEBSITE_EVAL_ID,
    DESIGNARENA_DATA_VIZ_EVAL_ID,
    DESIGNARENA_GAME_DEV_EVAL_ID,
    DESIGNARENA_3D_DESIGN_EVAL_ID,
    DESIGNARENA_SVG_EVAL_ID,
    DESIGNARENA_ASCII_EVAL_ID,
    DESIGNARENA_CODE_OVERALL_EVAL_ID,
)

PUBLIC_ONLY_CONFIGS = {
    HIL_EVAL_ID: replace(PUBLIC_BENCHMARK_EVALS[HIL_EVAL_ID], allow_empty_scores=True)
}
REQUIRED_PUBLIC_ONLY_CONFIGS = {HIL_EVAL_ID: PUBLIC_BENCHMARK_EVALS[HIL_EVAL_ID]}
SCALE_SOURCE_BY_URL = {
    PUBLIC_BENCHMARK_EVALS[HIL_EVAL_ID].source_url: HIL_SOURCE_TEXT,
    PUBLIC_BENCHMARK_EVALS[MCP_ATLAS_EVAL_ID].source_url: MCP_ATLAS_SOURCE_TEXT,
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
AA_EVAL_IDS = (
    AA_APEX_AGENTS_EVAL_ID,
    AA_CRITPT_EVAL_ID,
    AA_GDPVAL_EVAL_ID,
    AA_HLE_EVAL_ID,
    AA_IFBENCH_EVAL_ID,
    AA_INTELLIGENCE_INDEX_EVAL_ID,
    AA_ITBENCH_EVAL_ID,
    AA_LONG_CONTEXT_REASONING_EVAL_ID,
    AA_OMNISCIENCE_EVAL_ID,
    AA_SCICODE_EVAL_ID,
    AA_TAU2_TELECOM_EVAL_ID,
    AA_TERMINALBENCH_HARD_EVAL_ID,
)
# Artificial Analysis evals whose scores are not on the model pages.
AA_EVAL_PAGE_EVAL_IDS = (
    AA_APEX_AGENTS_EVAL_ID,
    AA_ITBENCH_EVAL_ID,
    AA_TAU2_TELECOM_EVAL_ID,
    AA_TERMINALBENCH_HARD_EVAL_ID,
    "evl_public_aa_enterprise_ops_gym",
)
VALS_BENCHMARK_VIEW_URL = "https://www.vals.ai/_astro/benchmark_view_test.json"
PUBLIC_SOURCE_BY_URL = {
    **SCALE_SOURCE_BY_URL,
    # Most Artificial Analysis evals read model pages. The fixture serves one
    # mapped model's page, which embeds every fixture model.
    f"{MODEL_PAGE_URL}gpt-5-6-sol": AA_SOURCE_TEXT,
    # The rest read their own eval page.
    **{
        PUBLIC_BENCHMARK_EVALS[eval_id].source_url: AA_SOURCE_TEXT
        for eval_id in AA_EVAL_PAGE_EVAL_IDS
        if eval_id in AA_EVAL_IDS
    },
    **{
        PUBLIC_BENCHMARK_EVALS[eval_id].source_url: _vals_page_text(
            "/_astro/benchmark_view_test.json"
        )
        for eval_id in VALS_EVAL_IDS
    },
    # Every Vals page in the fixture loads the same leaderboard JSON.
    VALS_BENCHMARK_VIEW_URL: VALS_SOURCE_TEXT,
    # All DesignArena evals POST to the same API endpoint, so the fake fetch
    # client resolves source text by the request URL rather than source_url.
    "https://www.designarena.ai/api/leaderboard": DESIGNARENA_SOURCE_TEXT,
}


class FakeFetchClient:
    def __init__(self, source_text: str | dict[str, str] | None = None) -> None:
        self.source_text = source_text
        self.calls = 0
        self.urls: list[str] = []

    async def fetch_text(
        self,
        url: str,
        *,
        max_bytes: int,
        timeout_seconds: float,
        request: object | None = None,
    ) -> str:
        self.calls += 1
        if self.source_text is None:
            raise BenchmarkFetchError("source unavailable")
        lookup_url = getattr(request, "url", None) or url
        self.urls.append(lookup_url)
        if isinstance(self.source_text, dict):
            source_text = self.source_text.get(lookup_url)
            if source_text is None:
                raise BenchmarkSourceNotFoundError("source unavailable")
            return source_text
        return self.source_text


class _FakeHttpxResponse:
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    def raise_for_status(self) -> None:
        return None

    async def aiter_bytes(self):
        for chunk in self._chunks:
            yield chunk


class _FakeHttpxClient:
    chunks: ClassVar[list[bytes]] = [b"ok"]

    def __init__(self, **kwargs: object) -> None:
        self.kwargs = kwargs

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    def stream(
        self, method: str, url: str, *, headers: object = None, content: object = None
    ) -> _FakeHttpxResponse:
        assert method == "GET"
        assert url == "https://benchmark.example/source"
        return _FakeHttpxResponse(self.chunks)


@pytest.mark.asyncio
async def test_httpx_benchmark_fetch_client_streams_and_enforces_limits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(benchmark_service.httpx, "AsyncClient", _FakeHttpxClient)
    client = HttpxBenchmarkFetchClient()
    _FakeHttpxClient.chunks = [b"he", b"llo"]

    assert (
        await client.fetch_text(
            "https://benchmark.example/source",
            max_bytes=5,
            timeout_seconds=1,
        )
        == "hello"
    )

    with pytest.raises(BenchmarkSourceTooLargeError):
        await client.fetch_text(
            "https://benchmark.example/source",
            max_bytes=4,
            timeout_seconds=1,
        )

    _FakeHttpxClient.chunks = [b"\xff"]
    with pytest.raises(BenchmarkFetchError):
        await client.fetch_text(
            "https://benchmark.example/source",
            max_bytes=10,
            timeout_seconds=1,
        )


@pytest.mark.asyncio
async def test_httpx_benchmark_fetch_client_retries_transient_upstream_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    statuses = [404, 404, 200]

    class _RetryResponse:
        def __init__(self, status_code: int) -> None:
            self.status_code = status_code
            self.request = httpx.Request("GET", "https://benchmark.example/source")

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise httpx.HTTPStatusError(
                    "upstream failure",
                    request=self.request,
                    response=httpx.Response(self.status_code, request=self.request),
                )

        async def aiter_bytes(self):
            yield b"ok"

    class _RetryClient:
        def __init__(self, **kwargs: object) -> None:
            pass

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        def stream(self, *args: object, **kwargs: object) -> _RetryResponse:
            return _RetryResponse(statuses.pop(0))

    async def _no_sleep(delay: float) -> None:
        return None

    monkeypatch.setattr(benchmark_service.httpx, "AsyncClient", _RetryClient)
    monkeypatch.setattr(benchmark_service.asyncio, "sleep", _no_sleep)

    assert (
        await HttpxBenchmarkFetchClient().fetch_text(
            "https://benchmark.example/source", max_bytes=10, timeout_seconds=1
        )
        == "ok"
    )
    assert statuses == []

    # A page that stays missing is reported as missing, not as unreachable.
    statuses.extend([404, 404, 404])
    with pytest.raises(BenchmarkSourceNotFoundError):
        await HttpxBenchmarkFetchClient().fetch_text(
            "https://benchmark.example/source", max_bytes=10, timeout_seconds=1
        )
    assert statuses == []


@pytest.mark.asyncio
async def test_httpx_benchmark_fetch_client_posts_to_request_url_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    class _PostFakeHttpxClient:
        def __init__(self, **kwargs: object) -> None:
            self.kwargs = kwargs

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        def stream(
            self,
            method: str,
            url: str,
            *,
            headers: object = None,
            content: object = None,
        ) -> _FakeHttpxResponse:
            captured["method"] = method
            captured["url"] = url
            captured["headers"] = headers
            captured["content"] = content
            return _FakeHttpxResponse([b'{"ok": true}'])

    monkeypatch.setattr(benchmark_service.httpx, "AsyncClient", _PostFakeHttpxClient)
    client = HttpxBenchmarkFetchClient()
    request = PublicBenchmarkFetchRequest(
        method="POST",
        body='{"arenaType":"models","category":"website"}',
        headers={"content-type": "application/json"},
        url="https://www.designarena.ai/api/leaderboard",
    )
    result = await client.fetch_text(
        "https://www.designarena.ai/leaderboard/website",
        max_bytes=1024,
        timeout_seconds=10,
        request=request,
    )
    assert result == '{"ok": true}'
    assert captured["method"] == "POST"
    assert captured["url"] == "https://www.designarena.ai/api/leaderboard"
    assert captured["content"] == '{"arenaType":"models","category":"website"}'
    assert captured["headers"] == {"content-type": "application/json"}


async def _build_sqlite_engine_and_factory() -> tuple[
    AsyncEngine, async_sessionmaker[AsyncSession]
]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def test_hil_extractor_uses_only_reviewed_aliases() -> None:
    results = extract_scale_leaderboard_results(
        HIL_SOURCE_TEXT, HIL_TEST_ALIASES
    ).results

    by_model = {result.model_id: result for result in results}
    assert by_model["openai/gpt-5.5"].score == 29.1
    assert by_model["openai/gpt-5.5"].thinking_level == "medium"
    assert by_model["openai/gpt-5.6-sol"].score == 32.33
    assert by_model["openai/gpt-5.6-sol"].thinking_level == "medium"
    assert by_model["anthropic/claude-fable-5"].score == 56.33
    assert by_model["anthropic/claude-fable-5"].thinking_level == "high"
    assert by_model["zai-org/GLM-5.2"].score == 43.67
    assert by_model["zai-org/GLM-5.2"].thinking_level == "max"
    # Kimi K2.6 left the router catalog, so it has no reviewed alias.
    assert "baseten/moonshotai/Kimi-K2.6" not in by_model
    assert "fireworks/moonshotai/Kimi-K2.6" not in by_model
    assert "openai/gpt-5.4-mini" not in by_model


def test_vals_ai_extractor_uses_only_reviewed_aliases() -> None:
    results = extract_vals_ai_results(VALS_SOURCE_TEXT, VALS_TEST_ALIASES).results

    by_model = {result.model_id: result for result in results}
    assert by_model["openai/gpt-5.6-sol"].score == 91.1
    assert by_model["openai/gpt-5.6-sol"].thinking_level == "xhigh"
    assert by_model["openai/gpt-4.1-mini"].score == 42.0
    assert by_model["openai/gpt-4.1-mini"].thinking_level == "off"
    assert by_model["openai/o4-mini"].score == 55.0
    assert "anthropic/claude-haiku-4-5" not in by_model
    assert "openai/gpt-5.5-pro" not in by_model
    assert "openai/gpt-5.4-mini" not in by_model


def test_vals_ai_benchmark_view_url_resolves_loader_asset() -> None:
    # Live Vals AI pages inline only a compact chart projection without effort
    # fields; the full leaderboard is a JSON asset named by the loader island.
    page_url = "https://www.vals.ai/benchmarks/corp_fin_v2"

    assert (
        vals_ai_benchmark_view_url(
            _vals_page_text("/_astro/benchmark_view_corp_fin_v2.CectKwl1.json"),
            page_url,
        )
        == "https://www.vals.ai/_astro/benchmark_view_corp_fin_v2.CectKwl1.json"
    )
    assert vals_ai_benchmark_view_url("no astro props", page_url) is None
    assert (
        vals_ai_benchmark_view_url(
            _vals_page_text("//169.254.169.254/latest/meta-data"), page_url
        )
        is None
    )
    assert (
        vals_ai_benchmark_view_url('<astro-island props="not-json">', page_url) is None
    )


@pytest.mark.asyncio
async def test_public_benchmark_sync_fails_when_vals_page_has_no_data_url() -> None:
    config = PUBLIC_BENCHMARK_EVALS[VALS_CORP_FIN_V2_EVAL_ID]
    service = PublicBenchmarkEvalService(
        FakeFetchClient({config.source_url: "<html></html>"}),
        configs={config.id: config},
    )
    engine, session_factory = await _build_sqlite_engine_and_factory()
    try:
        async with session_factory() as session:
            with pytest.raises(BenchmarkSyncError, match="no leaderboard data URL"):
                await service.sync_all(session, strict=True)
    finally:
        await engine.dispose()


def test_vals_ai_reviewed_mappings_restore_harness_rows_and_exclude_haiku_4_5() -> None:
    index = load_model_mapping_index()
    terminal_aliases = resolve_model_mapping(
        index,
        source_id="vals_ai",
        eval_id=VALS_TERMINAL_BENCH_2_1_EVAL_ID,
    )
    terminal_source = _vals_source_text(
        {
            "openai/gpt-5.5": {
                "accuracy": 76.404,
                "reasoning_effort": "high",
            },
            "openai/gpt-5.5-factory": {"accuracy": 57.303},
            "openai/gpt-5.5-codex": {"accuracy": 57.303},
            "anthropic/claude-fable-5": {"accuracy": 80.524},
            "anthropic/claude-opus-4-8": {
                "accuracy": 71.91,
                "compute_effort": "max",
            },
            "anthropic/claude-opus-4-8-claude-code": {"accuracy": 69.663},
            "anthropic/claude-haiku-4-5-20251001-thinking": {
                "accuracy": 43.82,
                "reasoning": True,
            },
            "deepseek/deepseek-v4-flash-0731": {
                "accuracy": 67.041,
                "reasoning": False,
            },
            "grok/grok-4.6": {
                "accuracy": 78.277,
                "reasoning_effort": "high",
            },
            "grok/grok-4.7": {
                "accuracy": 79.512,
                "reasoning_effort": "high",
            },
        }
    )

    terminal_extraction = extract_vals_ai_results(terminal_source, terminal_aliases)
    terminal_by_key = {
        (result.model_id, result.thinking_level): result
        for result in terminal_extraction.results
    }
    assert terminal_by_key[("anthropic/claude-fable-5", "max")].score == 80.524
    assert (
        terminal_by_key[("deepseek-ai/DeepSeek-V4-Flash-0731", "off")].score == 67.041
    )
    assert terminal_by_key[("xai/grok-4.6", "high")].score == 78.277
    assert terminal_by_key[("xai/grok-4.7", "high")].score == 79.512
    assert terminal_extraction.dropped_labels == ()
    assert "openai/gpt-5.5" in terminal_extraction.unmapped_labels
    assert "openai/gpt-5.5-factory" in terminal_extraction.unmapped_labels
    assert "openai/gpt-5.5-codex" in terminal_extraction.unmapped_labels
    assert (
        "anthropic/claude-haiku-4-5-20251001-thinking"
        in terminal_extraction.unmapped_labels
    )

    vibe_aliases = resolve_model_mapping(
        index,
        source_id="vals_ai",
        eval_id=VALS_VIBE_CODE_BENCH_EVAL_ID,
    )
    vibe_extraction = extract_vals_ai_results(
        _vals_source_text(
            {
                "anthropic/claude-sonnet-4-6": {
                    "accuracy": 51.476,
                    "compute_effort": "max",
                },
                "anthropic/claude-sonnet-4-6-claude-code": {"accuracy": 55.774},
            }
        ),
        vibe_aliases,
    )
    assert vibe_extraction.results == ()
    assert {
        "anthropic/claude-sonnet-4-6",
        "anthropic/claude-sonnet-4-6-claude-code",
    } <= set(vibe_extraction.unmapped_labels)

    corp_fin_aliases = resolve_model_mapping(
        index,
        source_id="vals_ai",
        eval_id=VALS_CORP_FIN_V2_EVAL_ID,
    )
    corp_fin_extraction = extract_vals_ai_results(
        _vals_source_text(
            {
                "openai/gpt-4.1-mini-2025-04-14": {
                    "accuracy": 57.926,
                    "reasoning_effort": "high",
                }
            }
        ),
        corp_fin_aliases,
    )
    assert corp_fin_extraction.results == ()
    assert "openai/gpt-4.1-mini-2025-04-14" in corp_fin_extraction.unmapped_labels


def test_vals_ai_extractor_handles_malformed_and_sparse_props() -> None:
    assert (
        vals_ai_extractor.extract_vals_ai_results(
            "not json",
            _alias_mapping({"router/model": ("model a",)}),
        ).results
        == ()
    )
    assert vals_ai_extractor._overall_results('{"tasks": {}}') == (None, None)
    assert vals_ai_extractor._mapping_value("bad", "field") is None
    assert vals_ai_extractor._string_value("bad", "field") is None
    assert vals_ai_extractor._accuracy("bad") is None
    assert vals_ai_extractor._accuracy({"accuracy": "n/a"}) is None
    assert vals_ai_extractor._accuracy({"accuracy": True}) is None
    assert vals_ai_extractor._accuracy({"accuracy": float("nan")}) is None
    assert vals_ai_extractor._thinking_level({"reasoning_effort": "none"}) == "off"
    assert vals_ai_extractor._thinking_level({"compute_effort": "max"}) == "max"
    assert vals_ai_extractor._thinking_level({"reasoning": False}) == "off"
    assert vals_ai_extractor._thinking_level({"reasoning": True}) is None
    assert vals_ai_extractor._date(None) is None
    source_text = _vals_source_text(
        {
            "Model A": 12.5,
            "Model B": "n/a",
        },
        updated="2026-06-09T12:00:00Z",
    )

    extraction = vals_ai_extractor.extract_vals_ai_results(
        source_text,
        _alias_mapping(
            {
                "router/model-a": (" model a ",),
                "router/model-b": ("model b",),
                "router/model-c": ("missing",),
            },
            thinking_level="low",
        ),
    )
    results = extraction.results

    assert len(results) == 1
    assert results[0].model_id == "router/model-a"
    assert results[0].score == 12.5
    assert results[0].row_name == "Model A"
    assert results[0].date == "2026-06-09"
    assert results[0].thinking_level == "low"
    assert results[0].cost_per_task is None


def test_vals_ai_extracts_only_published_nonnegative_task_costs() -> None:
    extraction = extract_vals_ai_results(
        _vals_source_text(
            {
                "Model Zero": {"accuracy": 50, "cost_per_test": 0},
                "Model Missing": {"accuracy": 60},
                "Model Invalid": {"accuracy": 70, "cost_per_test": -1},
            }
        ),
        _alias_mapping(
            {
                "router/zero": ("Model Zero",),
                "router/missing": ("Model Missing",),
                "router/invalid": ("Model Invalid",),
            },
            thinking_level="low",
        ),
    )
    costs = {result.model_id: result.cost_per_task for result in extraction.results}
    assert costs == {"router/zero": 0, "router/missing": None, "router/invalid": None}


def test_vals_ai_extractor_requires_exact_level_for_source_reported_aliases() -> None:
    source_text = _vals_source_text(
        {
            "Model High": {"accuracy": 12.5, "reasoning_effort": "high"},
            "Model Compute": {"accuracy": 15.0, "compute_effort": "max"},
            "Model Off": {"accuracy": 10.0, "reasoning": False},
            "Model Unknown": {"accuracy": 9.0, "reasoning": True},
        }
    )
    aliases = _alias_mapping(
        {
            "router/high": (("Model High", None),),
            "router/compute": (("Model Compute", None),),
            "router/off": (("Model Off", None),),
            "router/unknown": (("Model Unknown", None),),
        }
    )

    extraction = extract_vals_ai_results(source_text, aliases)

    by_model = {result.model_id: result for result in extraction.results}
    assert by_model["router/high"].thinking_level == "high"
    assert by_model["router/compute"].thinking_level == "max"
    assert by_model["router/off"].thinking_level == "off"
    assert "router/unknown" not in by_model
    assert "Model Unknown" not in extraction.unmapped_labels
    assert extraction.dropped_labels == (
        "Model Unknown -> router/unknown: unresolved thinking level",
    )


def test_vals_ai_extractor_reports_dropped_rows_without_scores() -> None:
    source_text = _vals_source_text(
        {
            "Model Scoreless": {"reasoning_effort": "high"},
            "Model Fine": {"accuracy": 50.0, "reasoning_effort": "high"},
        }
    )
    aliases = _alias_mapping(
        {
            "router/scoreless": (("Model Scoreless", None),),
            "router/fine": (("Model Fine", None),),
        }
    )

    extraction = extract_vals_ai_results(source_text, aliases)

    assert {result.model_id for result in extraction.results} == {"router/fine"}
    assert extraction.dropped_labels == (
        "Model Scoreless -> router/scoreless: missing accuracy",
    )
    assert extraction.unmapped_labels == ()


def test_scale_ai_parser_handles_edges_and_selects_best_row() -> None:
    assert scale_ai_extractor._leaderboard_entries("missing") == ()
    assert scale_ai_extractor._leaderboard_entries('x\\"entries\\":not-an-array') == ()
    assert scale_ai_extractor._leaderboard_entries('x\\"entries\\":{}') == ()
    assert scale_ai_extractor._find_escaped_json_array_end("[", 0) is None

    source_text = _scale_source_text(
        [
            {"model": "Alpha Model", "score": 10, "createdAt": "2025-01-01T00:00:00Z"},
            {"model": "alpha-model", "score": 12, "createdAt": "2024-01-01T00:00:00Z"},
            {"model": "alpha_model", "score": 12, "createdAt": "2026-01-01T00:00:00Z"},
            {"model": "Beta", "score": "unknown", "createdAt": "bad-date"},
            {"model": "Gamma", "score": 7},
            {"score": 5, "createdAt": "2026-01-01T00:00:00Z"},
            "not-a-row",
        ]
    )

    extraction = scale_ai_extractor.extract_scale_leaderboard_results(
        source_text,
        _alias_mapping(
            {
                "router/alpha": ("alpha model",),
                "router/beta": ("beta",),
                "router/gamma": ("gamma",),
                "router/missing": ("missing",),
            },
            thinking_level="high",
        ),
    )
    results = extraction.results

    by_model = {result.model_id: result for result in results}
    assert by_model["router/alpha"].score == 12.0
    assert by_model["router/alpha"].row_name == "alpha_model"
    assert by_model["router/alpha"].date == "2026-01-01"
    assert by_model["router/alpha"].thinking_level == "high"
    assert by_model["router/gamma"].score == 7.0
    assert by_model["router/gamma"].date is None
    assert "router/beta" not in by_model


def test_designarena_extractor_maps_reviewed_aliases() -> None:
    extraction = extract_designarena_results(
        DESIGNARENA_SOURCE_TEXT, DESIGNARENA_TEST_ALIASES
    )

    by_model = {result.model_id: result for result in extraction.results}
    assert by_model["anthropic/claude-opus-5"].score == 1401
    assert by_model["anthropic/claude-opus-5"].thinking_level == "high"
    assert by_model["openai/gpt-5.6-sol"].score == 1368
    assert by_model["openai/gpt-5.6-sol"].thinking_level == "medium"
    assert by_model["anthropic/claude-fable-5"].score == 1349
    assert by_model["anthropic/claude-fable-5"].thinking_level == "high"
    assert "yoda" not in by_model
    assert "yoda" in extraction.unmapped_labels


def test_designarena_extractor_rejects_malformed_json() -> None:
    assert (
        extract_designarena_results(
            "not-json",
            _alias_mapping({"openai/gpt-5.6-sol": ("gpt-5.6-sol", "medium")}),
        ).results
        == ()
    )


def test_designarena_extractor_rejects_unsuccessful_response() -> None:
    source_text = json.dumps({"success": False, "data": []})
    assert (
        extract_designarena_results(
            source_text,
            _alias_mapping({"openai/gpt-5.6-sol": ("gpt-5.6-sol", "medium")}),
        ).results
        == ()
    )


def test_designarena_extractor_handles_unreviewed_model() -> None:
    results = extract_designarena_results(
        DESIGNARENA_SOURCE_TEXT,
        _alias_mapping(
            {"anthropic/claude-sonnet-4-6": (("claude-sonnet-4-6", "off"),)}
        ),
    ).results
    assert len(results) == 1
    assert results[0].score == 1309
    assert results[0].thinking_level == "off"


def test_designarena_extractor_rejects_bool_elo_values() -> None:
    source_text = json.dumps(
        {
            "success": True,
            "arenaType": "models",
            "category": "uicomponent",
            "data": [{"modelId": "test-model", "elo": True}],
        }
    )
    assert (
        extract_designarena_results(
            source_text,
            _alias_mapping({"router/test": (("test-model", "off"),)}),
        ).results
        == ()
    )


def test_designarena_extractor_rejects_missing_data_field() -> None:
    source_text = json.dumps({"success": True})
    assert (
        extract_designarena_results(
            source_text,
            _alias_mapping({"openai/gpt-5.6-sol": ("gpt-5.6-sol", "medium")}),
        ).results
        == ()
    )


def test_designarena_eval_configs_have_correct_post_categories() -> None:
    """Each DesignArena eval POSTs the right category to the shared API URL."""
    expected_categories = {
        DESIGNARENA_UI_COMPONENTS_EVAL_ID: "uicomponent",
        DESIGNARENA_WEBSITE_EVAL_ID: "website",
        DESIGNARENA_DATA_VIZ_EVAL_ID: "dataviz",
        DESIGNARENA_GAME_DEV_EVAL_ID: "gamedev",
        DESIGNARENA_3D_DESIGN_EVAL_ID: "3d",
        DESIGNARENA_SVG_EVAL_ID: "svg",
        DESIGNARENA_ASCII_EVAL_ID: "ascii",
        DESIGNARENA_CODE_OVERALL_EVAL_ID: "allcategories",
    }
    for eval_id, expected_category in expected_categories.items():
        config = PUBLIC_BENCHMARK_EVALS[eval_id]
        assert config.source_id == "designarena"
        assert config.extractor is extract_designarena_results
        assert config.fetch_request is not None
        assert config.fetch_request.method == "POST"
        assert config.fetch_request.url == (
            "https://www.designarena.ai/api/leaderboard"
        )
        body = json.loads(config.fetch_request.body)
        assert body == {"arenaType": "models", "category": expected_category}
        assert config.fetch_request.headers["referer"] == config.source_url


def test_artificial_analysis_fraction_extractor_scales_reviewed_aliases() -> None:
    results = extract_critpt_results(AA_SOURCE_TEXT, AA_TEST_ALIASES).results

    by_model = {result.model_id: result for result in results}
    assert by_model["openai/gpt-5.5-pro"].score == pytest.approx(30.5714285714286)
    assert by_model["openai/gpt-5.5-pro"].row_name == "GPT-5.5 Pro (xhigh)"
    assert by_model["openai/gpt-5.6-sol"].score == pytest.approx(27.1428571428571)
    assert by_model["openai/gpt-4.1-mini"].score == 0
    assert by_model["openai/o4-mini"].score == pytest.approx(1.0)
    assert by_model["openai/o4-mini"].row_name == "o4-mini"
    assert "openai/gpt-5.4-mini" not in by_model


def test_artificial_analysis_skips_models_without_score() -> None:
    source_text = _aa_source_text(
        [
            _aa_model(alias="missing-score", name="Missing", fields={}),
            _aa_model(alias="neighbor-score", name="Neighbor", fields={"critpt": 0.99}),
        ]
    )

    extraction = extract_artificial_analysis_results(
        source_text,
        CRITPT_SPEC,
        _alias_mapping({"test/router-model": ("missing-score",)}),
    )

    assert extraction.results == ()


def test_artificial_analysis_emits_one_score_per_reasoning_level() -> None:
    source_text = _aa_source_text(
        [
            _aa_model(
                alias="deepseek-v4-pro-high",
                name="DeepSeek V4 Pro High",
                fields={"critpt": 0.8},
            ),
            _aa_model(
                alias="deepseek-v4-pro-medium",
                name="DeepSeek V4 Pro Medium",
                fields={"critpt": 0.6},
            ),
        ]
    )
    aliases = _alias_mapping(
        {
            "fireworks/deepseek-ai/DeepSeek-V4-Pro": (
                ("deepseek-v4-pro-high", "high"),
                ("deepseek-v4-pro-medium", "medium"),
            )
        }
    )

    extraction = extract_critpt_results(source_text, aliases)

    by_level = {result.thinking_level: result for result in extraction.results}
    assert set(by_level) == {"high", "medium"}
    assert by_level["high"].score == 80.0
    assert by_level["medium"].score == 60.0


def test_artificial_analysis_maps_exact_glm_5_3_rows() -> None:
    aliases = resolve_model_mapping(
        load_model_mapping_index(),
        source_id="artificial_analysis",
        eval_id=AA_CRITPT_EVAL_ID,
    )
    source_text = _aa_source_text(
        [
            _aa_model(alias="glm-5-3", name="GLM-5.3 (max)", fields={"critpt": 0.19}),
            _aa_model(
                alias="glm-5-3-flash", name="GLM-5.3-Flash", fields={"critpt": 0.15}
            ),
        ]
    )

    extraction = extract_artificial_analysis_results(source_text, CRITPT_SPEC, aliases)

    glm_results = {
        result.model_id: (result.score, result.thinking_level, result.row_name)
        for result in extraction.results
    }
    assert glm_results == {
        "zai-org/GLM-5.3": (pytest.approx(19.0), "max", "GLM-5.3 (max)"),
        "zai-org/GLM-5.3-Flash": (pytest.approx(15.0), "max", "GLM-5.3-Flash"),
    }


@pytest.mark.parametrize(
    ("eval_id", "score", "thinking_level"),
    (
        (VALS_GPQA_EVAL_ID, 93.434, "max"),
        (VALS_LIVE_CODE_BENCH_EVAL_ID, 90.515, "max"),
        (VALS_MMLU_PRO_EVAL_ID, 92.375, "max"),
        (VALS_MEDCODE_EVAL_ID, 53.509, "max"),
        (VALS_MEDSCRIBE_EVAL_ID, 91.294, "max"),
        (VALS_TAX_EVAL_V2_EVAL_ID, 75.961, "max"),
        (VALS_LEGAL_BENCH_EVAL_ID, 88.511, "max"),
        (VALS_MMMU_PRO_EVAL_ID, 90.636, "max"),
        (VALS_MORTGAGE_TAX_EVAL_ID, 70.786, "max"),
        (VALS_VIBE_CODE_BENCH_EVAL_ID, 90.263, "max"),
        (VALS_TERMINAL_BENCH_2_1_EVAL_ID, 85.019, "high"),
        (VALS_FINANCE_AGENT_V2_EVAL_ID, 58.877, "max"),
    ),
)
def test_vals_ai_extracts_exact_fable_5_1_scores(
    eval_id: str, score: float, thinking_level: str
) -> None:
    aliases = resolve_model_mapping(
        load_model_mapping_index(),
        source_id="vals_ai",
        eval_id=eval_id,
    )
    extraction = extract_vals_ai_results(
        _vals_source_text(
            {
                "anthropic/claude-fable-5-1": {
                    "accuracy": score,
                    "compute_effort": thinking_level,
                }
            },
            updated="2026-09-01",
        ),
        aliases,
    )
    fable_results = [
        result
        for result in extraction.results
        if result.model_id == "anthropic/claude-fable-5-1"
    ]

    assert len(fable_results) == 1
    assert fable_results[0].score == score
    assert fable_results[0].thinking_level == thinking_level
    assert fable_results[0].row_name == "anthropic/claude-fable-5-1"


@pytest.mark.parametrize(
    ("eval_id", "score", "updated"),
    (
        (VALS_GPQA_EVAL_ID, 88.132, "2026-08-26"),
        (VALS_LEGAL_BENCH_EVAL_ID, 84.837, "2026-08-19"),
        (VALS_LIVE_CODE_BENCH_EVAL_ID, 80.535, "2026-08-19"),
        (VALS_MMLU_PRO_EVAL_ID, 86.77, "2026-08-19"),
        (VALS_SWE_BENCH_VERIFIED_EVAL_ID, 95.4, "2026-08-26"),
        (VALS_TERMINAL_BENCH_2_1_EVAL_ID, 71.536, "2026-08-26"),
    ),
)
def test_vals_ai_extracts_exact_glm_5_3_scores(
    eval_id: str, score: float, updated: str
) -> None:
    aliases = resolve_model_mapping(
        load_model_mapping_index(),
        source_id="vals_ai",
        eval_id=eval_id,
    )
    extraction = extract_vals_ai_results(
        _vals_source_text(
            {
                "zai/glm-5.3": {
                    "accuracy": score,
                    "reasoning_effort": "max",
                }
            },
            updated=updated,
        ),
        aliases,
    )
    glm_results = [
        result for result in extraction.results if result.model_id == "zai-org/GLM-5.3"
    ]

    assert len(glm_results) == 1
    assert glm_results[0].score == score
    assert glm_results[0].thinking_level == "max"
    assert glm_results[0].row_name == "zai/glm-5.3"
    assert glm_results[0].date == updated


@pytest.mark.parametrize(
    ("eval_id", "fields", "expected_score"),
    (
        (AA_APEX_AGENTS_EVAL_ID, {"apexAgents": 0.25}, 25.0),
        (AA_CRITPT_EVAL_ID, {"critpt": 0.25}, 25.0),
        (AA_GDPVAL_EVAL_ID, {"gdpval": 1758.29}, 1758.29),
        (AA_HLE_EVAL_ID, {"hle": 0.25}, 25.0),
        (AA_IFBENCH_EVAL_ID, {"ifbench": 0.25}, 25.0),
        (AA_INTELLIGENCE_INDEX_EVAL_ID, {"intelligenceIndex": 57.5}, 57.5),
        (AA_ITBENCH_EVAL_ID, {"itbenchSre": 0.25}, 25.0),
        (AA_LONG_CONTEXT_REASONING_EVAL_ID, {"lcr": 0.25}, 25.0),
        (AA_OMNISCIENCE_EVAL_ID, {"omniscience": -12.5}, -12.5),
        (AA_SCICODE_EVAL_ID, {"scicode": 0.25}, 25.0),
        (AA_TAU2_TELECOM_EVAL_ID, {"tau2": 0.25}, 25.0),
        (AA_TERMINALBENCH_HARD_EVAL_ID, {"terminalbenchHard": 0.25}, 25.0),
        ("evl_public_aa_analyst_agent", {"analystAgent": 0.25}, 25.0),
        (
            "evl_public_aa_briefcase",
            {"briefcaseBreakdown": {"overall": {"elo": 1821.85}}},
            1821.85,
        ),
        (
            "evl_public_aa_automationbench",
            {"automationBenchPartialScore": 0.25},
            25.0,
        ),
        ("evl_public_aa_enterprise_ops_gym", {"enterpriseOpsGym": 0.25}, 25.0),
        ("evl_public_aa_gdp_pdf", {"gdpPdfAllPass": 0.25}, 25.0),
        ("evl_public_aa_gpqa_diamond", {"gpqa": 0.25}, 25.0),
        ("evl_public_aa_harvey_lab", {"harveyLab": 0.25}, 25.0),
        ("evl_public_aa_mlcr", {"mlcrOverall": 0.25}, 25.0),
        ("evl_public_aa_mmmu_pro", {"mmmuPro": 0.25}, 25.0),
        ("evl_public_aa_tau3_banking", {"tauBanking": 0.25}, 25.0),
        ("evl_public_aa_terminalbench_2_1", {"terminalBench21": 0.25}, 25.0),
        ("evl_public_aa_terminalbench_4_0", {"terminalBench40": 0.25}, 25.0),
    ),
)
def test_artificial_analysis_evals_read_reviewed_score_fields(
    eval_id: str, fields: dict[str, object], expected_score: float
) -> None:
    config = PUBLIC_BENCHMARK_EVALS[eval_id]
    source_text = _aa_source_text(
        [_aa_model(alias="test-model", name="Test model", fields=fields)]
    )

    extraction = config.extractor(
        source_text, _alias_mapping({"test/model": ("test-model",)})
    )

    assert (config.load_source is None) == (eval_id in AA_EVAL_PAGE_EVAL_IDS)
    assert [result.score for result in extraction.results] == [
        pytest.approx(expected_score)
    ]
    assert extraction.results[0].row_name == "Test model"
    assert extraction.unmapped_labels == ()


def test_artificial_analysis_maps_grok_4_6_reasoning_efforts() -> None:
    aliases = resolve_model_mapping(
        load_model_mapping_index(),
        source_id="artificial_analysis",
        eval_id=AA_INTELLIGENCE_INDEX_EVAL_ID,
    )
    source_text = _aa_source_text(
        [
            _aa_model(
                alias="grok-4-6-medium",
                name="Grok 4.6 (medium)",
                fields={"intelligenceIndex": 55.1},
            ),
            _aa_model(
                alias="grok-4-6",
                name="Grok 4.6 (high)",
                fields={"intelligenceIndex": 60.92297113115},
            ),
            _aa_model(
                alias="grok-4-6-xhigh",
                name="Grok 4.6 (xhigh)",
                fields={"intelligenceIndex": 62.4},
            ),
        ]
    )

    extraction = extract_intelligence_index_results(source_text, aliases)

    grok_results = {
        result.thinking_level: result
        for result in extraction.results
        if result.model_id == "xai/grok-4.6"
    }
    assert set(grok_results) == {"medium", "high", "xhigh"}
    assert grok_results["medium"].score == pytest.approx(55.1)
    assert grok_results["medium"].row_name == "Grok 4.6 (medium)"
    assert grok_results["high"].score == pytest.approx(60.92297113115)
    assert grok_results["high"].row_name == "Grok 4.6 (high)"
    assert grok_results["xhigh"].score == pytest.approx(62.4)
    assert grok_results["xhigh"].row_name == "Grok 4.6 (xhigh)"


def test_artificial_analysis_maps_grok_4_7_reasoning_efforts() -> None:
    aliases = resolve_model_mapping(
        load_model_mapping_index(),
        source_id="artificial_analysis",
        eval_id=AA_INTELLIGENCE_INDEX_EVAL_ID,
    )
    source_text = _aa_source_text(
        [
            _aa_model(
                alias="grok-4-7-high",
                name="Grok 4.7 (high)",
                fields={"intelligenceIndex": 46.3321770885625},
            ),
            _aa_model(
                alias="grok-4-7",
                name="Grok 4.7 (xhigh)",
                fields={"intelligenceIndex": 46.4465506302286},
            ),
        ]
    )

    extraction = extract_intelligence_index_results(source_text, aliases)

    grok_results = {
        result.thinking_level: (result.score, result.row_name)
        for result in extraction.results
        if result.model_id == "xai/grok-4.7"
    }
    assert grok_results == {
        "high": (pytest.approx(46.3321770885625), "Grok 4.7 (high)"),
        "xhigh": (pytest.approx(46.4465506302286), "Grok 4.7 (xhigh)"),
    }


def test_artificial_analysis_maps_kimi_k3_efforts() -> None:
    aliases = resolve_model_mapping(
        load_model_mapping_index(),
        source_id="artificial_analysis",
        eval_id=AA_INTELLIGENCE_INDEX_EVAL_ID,
    )
    source_text = _aa_source_text(
        [
            _aa_model(
                alias="kimi-k3-low",
                name="Kimi K3 (low)",
                fields={"intelligenceIndex": 48.25},
            ),
            _aa_model(
                alias="kimi-k3",
                name="Kimi K3 (max)",
                fields={"intelligenceIndex": 59.7},
            ),
        ]
    )

    extraction = extract_intelligence_index_results(source_text, aliases)

    kimi_scores = {
        result.thinking_level: result.score
        for result in extraction.results
        if result.model_id == "moonshotai/Kimi-K3"
    }
    assert kimi_scores == {"low": 48.25, "max": 59.7}


def test_artificial_analysis_maps_every_gpt_6_sol_and_luna_effort() -> None:
    aliases = resolve_model_mapping(
        load_model_mapping_index(),
        source_id="artificial_analysis",
        eval_id=AA_GDPVAL_EVAL_ID,
    )
    source_text = _aa_source_text(
        [
            _aa_model(
                alias=alias,
                name=f"{model_name} ({level})",
                fields={"gdpval": score},
            )
            for model_name, prefix, scores in (
                (
                    "GPT-6 Sol",
                    "gpt-6-sol",
                    (1200.0, 1210.0, 1220.0, 1230.0, 1240.0, 1250.0),
                ),
                (
                    "GPT-6 Luna",
                    "gpt-6-luna",
                    (1100.0, 1110.0, 1120.0, 1130.0, 1140.0, 1150.0),
                ),
            )
            for level, alias, score in zip(
                ("off", "low", "medium", "high", "xhigh", "max"),
                (
                    f"{prefix}-non-reasoning",
                    f"{prefix}-low",
                    f"{prefix}-medium",
                    f"{prefix}-high",
                    f"{prefix}-xhigh",
                    prefix,
                ),
                scores,
            )
        ]
    )

    extraction = extract_gdpval_results(source_text, aliases)

    scores_by_model = {
        model_id: {
            result.thinking_level: result.score
            for result in extraction.results
            if result.model_id == model_id
        }
        for model_id in ("openai/gpt-6-sol", "openai/gpt-6-luna")
    }
    assert scores_by_model == {
        "openai/gpt-6-sol": {
            "off": 1200.0,
            "low": 1210.0,
            "medium": 1220.0,
            "high": 1230.0,
            "xhigh": 1240.0,
            "max": 1250.0,
        },
        "openai/gpt-6-luna": {
            "off": 1100.0,
            "low": 1110.0,
            "medium": 1120.0,
            "high": 1130.0,
            "xhigh": 1140.0,
            "max": 1150.0,
        },
    }


def test_artificial_analysis_maps_every_claude_sonnet_5_effort() -> None:
    aliases = resolve_model_mapping(
        load_model_mapping_index(),
        source_id="artificial_analysis",
        eval_id=AA_GDPVAL_EVAL_ID,
    )
    source_text = _aa_source_text(
        [
            _aa_model(
                alias=alias,
                name=row_name,
                fields={"gdpval": score},
            )
            for alias, row_name, score in (
                (
                    "claude-sonnet-5-non-reasoning",
                    "Claude Sonnet 5 (Non-reasoning)",
                    1368.87,
                ),
                ("claude-sonnet-5-low", "Claude Sonnet 5 (low)", 1214.07),
                (
                    "claude-sonnet-5-medium",
                    "Claude Sonnet 5 (medium)",
                    1302.06,
                ),
                ("claude-sonnet-5-high", "Claude Sonnet 5 (high)", 1399.67),
                (
                    "claude-sonnet-5-xhigh",
                    "Claude Sonnet 5 (xhigh)",
                    1507.52,
                ),
                ("claude-sonnet-5", "Claude Sonnet 5 (max)", 1603.03),
            )
        ]
    )

    extraction = extract_gdpval_results(source_text, aliases)

    sonnet_scores = {
        result.thinking_level: result.score
        for result in extraction.results
        if result.model_id == "anthropic/claude-sonnet-5"
    }
    assert sonnet_scores == {
        "off": 1368.87,
        "low": 1214.07,
        "medium": 1302.06,
        "high": 1399.67,
        "xhigh": 1507.52,
        "max": 1603.03,
    }


def test_artificial_analysis_maps_every_claude_opus_5_effort() -> None:
    aliases = resolve_model_mapping(
        load_model_mapping_index(),
        source_id="artificial_analysis",
        eval_id=AA_GDPVAL_EVAL_ID,
    )
    source_text = _aa_source_text(
        [
            _aa_model(
                alias=alias,
                name=row_name,
                fields={"gdpval": score},
            )
            for alias, row_name, score in (
                ("claude-opus-5-low", "Claude Opus 5 (low)", 1453.95),
                ("claude-opus-5-medium", "Claude Opus 5 (medium)", 1631.63),
                ("claude-opus-5-high", "Claude Opus 5 (high)", 1740.52),
                ("claude-opus-5-xhigh", "Claude Opus 5 (xhigh)", 1827.24),
                ("claude-opus-5", "Claude Opus 5 (max)", 1860.57),
            )
        ]
    )

    extraction = extract_gdpval_results(source_text, aliases)

    opus_scores = {
        result.thinking_level: result.score
        for result in extraction.results
        if result.model_id == "anthropic/claude-opus-5"
    }
    assert opus_scores == {
        "low": 1453.95,
        "medium": 1631.63,
        "high": 1740.52,
        "xhigh": 1827.24,
        "max": 1860.57,
    }


def test_artificial_analysis_maps_every_haiku_5_5_effort() -> None:
    aliases = resolve_model_mapping(
        load_model_mapping_index(),
        source_id="artificial_analysis",
        eval_id=AA_GDPVAL_EVAL_ID,
    )
    # Reviewed GDPval-AA scorecards; the dateless row is explicitly Max.
    source_text = _aa_source_text(
        [
            _aa_model(alias=alias, name=name, fields={"gdpval": score})
            for alias, name, score in (
                ("claude-haiku-5-5-low", "Claude Haiku 5.5 (Low)", 1122.82),
                ("claude-haiku-5-5-medium", "Claude Haiku 5.5 (Medium)", 1274.5),
                ("claude-haiku-5-5-high", "Claude Haiku 5.5 (High)", 1417.55),
                ("claude-haiku-5-5-xhigh", "Claude Haiku 5.5 (Xhigh)", 1513.05),
                ("claude-haiku-5-5", "Claude Haiku 5.5 (Max)", 1618.33),
                ("claude-4-5-haiku", "Claude 4.5 Haiku", 900),
            )
        ]
    )
    results = extract_gdpval_results(source_text, aliases).results
    assert {(r.model_id, r.thinking_level): r.score for r in results} == {
        ("anthropic/claude-haiku-5-5", "low"): 1122.82,
        ("anthropic/claude-haiku-5-5", "medium"): 1274.5,
        ("anthropic/claude-haiku-5-5", "high"): 1417.55,
        ("anthropic/claude-haiku-5-5", "xhigh"): 1513.05,
        ("anthropic/claude-haiku-5-5", "max"): 1618.33,
    }


@pytest.mark.parametrize("effort", ["max", "high", None])
def test_vals_ai_haiku_5_5_uses_only_source_reported_effort(effort: str | None) -> None:
    aliases = resolve_model_mapping(
        load_model_mapping_index(),
        source_id="vals_ai",
        eval_id=VALS_FINANCE_AGENT_V2_EVAL_ID,
    )
    source_text = _vals_source_text(
        {
            "anthropic/claude-haiku-5-5": {
                "accuracy": 54.138,
                "compute_effort": effort,
                "cost_per_test": 0.025,
            },
            "anthropic/claude-haiku-4-5-20251001-thinking": {"accuracy": 31.01},
        },
        updated="2026-10-15",
    )
    extraction = extract_vals_ai_results(source_text, aliases)
    if effort is None:
        assert extraction.results == ()
        assert extraction.dropped_labels == (
            "anthropic/claude-haiku-5-5 -> anthropic/claude-haiku-5-5: unresolved thinking level",
        )
    else:
        assert extraction.results == (
            PublicBenchmarkResult(
                model_id="anthropic/claude-haiku-5-5",
                score=54.138,
                row_name="anthropic/claude-haiku-5-5",
                date="2026-10-15",
                thinking_level=effort,
                cost_per_task=0.025,
            ),
        )
    assert extraction.unmapped_labels == (
        "anthropic/claude-haiku-4-5-20251001-thinking",
    )


def test_designarena_maps_exact_haiku_5_5_row_with_reviewed_max_assumption() -> None:
    aliases = resolve_model_mapping(
        load_model_mapping_index(),
        source_id="designarena",
        eval_id=DESIGNARENA_CODE_OVERALL_EVAL_ID,
    )
    extraction = extract_designarena_results(
        json.dumps(
            {
                "success": True,
                "data": [
                    {"modelId": "claude-haiku-5-5", "elo": 1280},
                    {"modelId": "claude-haiku-4-5", "elo": 1117},
                ],
            }
        ),
        aliases,
    )
    assert [(r.model_id, r.thinking_level, r.score) for r in extraction.results] == [
        ("anthropic/claude-haiku-5-5", "max", 1280),
    ]
    assert extraction.unmapped_labels == ("claude-haiku-4-5",)


def test_vals_ai_maps_source_reported_claude_sonnet_5_effort() -> None:
    aliases = resolve_model_mapping(
        load_model_mapping_index(),
        source_id="vals_ai",
        eval_id=VALS_GPQA_EVAL_ID,
    )
    source_text = _vals_source_text(
        {
            "anthropic/claude-sonnet-5": {
                "accuracy": 88.889,
                "compute_effort": "max",
            }
        },
        updated="2026-07-23",
    )

    extraction = extract_vals_ai_results(source_text, aliases)

    sonnet_results = [
        result
        for result in extraction.results
        if result.model_id == "anthropic/claude-sonnet-5"
    ]
    assert len(sonnet_results) == 1
    assert sonnet_results[0].score == 88.889
    assert sonnet_results[0].thinking_level == "max"
    assert sonnet_results[0].date == "2026-07-23"


def test_vals_ai_skips_claude_opus_5_without_source_reported_effort() -> None:
    aliases = resolve_model_mapping(
        load_model_mapping_index(),
        source_id="vals_ai",
        eval_id=VALS_GPQA_EVAL_ID,
    )
    source_text = _vals_source_text(
        {
            "anthropic/claude-opus-5": {
                "accuracy": 91.667,
                "reasoning_effort": None,
                "compute_effort": None,
            }
        },
        updated="2026-07-23",
    )

    extraction = extract_vals_ai_results(source_text, aliases)

    opus_results = [
        result
        for result in extraction.results
        if result.model_id == "anthropic/claude-opus-5"
    ]
    assert opus_results == []
    assert extraction.dropped_labels == (
        "anthropic/claude-opus-5 -> anthropic/claude-opus-5: unresolved thinking level",
    )


def test_artificial_analysis_reports_unmapped_scored_slugs() -> None:
    source_text = _aa_source_text(
        [
            _aa_model(alias="claimed", name="Claimed", fields={"critpt": 0.1}),
            _aa_model(alias="unmapped", name="Unmapped", fields={"critpt": 0.2}),
            _aa_model(alias="null-score", name="Null Score", fields={"critpt": None}),
            _aa_model(alias="missing-score", name="Missing", fields={}),
            _aa_model(alias="unmapped-2", name="Unmapped 2", fields={"critpt": 0.3}),
            _aa_model(
                alias="deprecated",
                name="Deprecated",
                fields={"critpt": 0.4, "deprecated": True},
            ),
        ]
    )

    extraction = extract_critpt_results(
        source_text,
        _alias_mapping({"test/router-model": ("claimed",)}, thinking_level="xhigh"),
    )

    assert extraction.unmapped_labels == ("unmapped", "unmapped-2")
    assert extraction.results[0].thinking_level == "xhigh"


def test_artificial_analysis_index_extractor_skips_null_scores() -> None:
    results = extract_intelligence_index_results(
        AA_SOURCE_TEXT, AA_TEST_ALIASES
    ).results

    by_model = {result.model_id: result for result in results}
    assert "openai/gpt-5.5-pro" not in by_model
    assert by_model["openai/gpt-5.6-sol"].score == 61.25
    assert by_model["openai/gpt-4.1-mini"].score == 35.0


def test_artificial_analysis_index_extractor_skips_estimated_scores() -> None:
    source_text = _aa_source_text(
        [
            _aa_model(
                alias="measured",
                name="Measured",
                fields={
                    "intelligenceIndex": 57.5,
                    "intelligenceIndexIsEstimated": False,
                },
            ),
            _aa_model(
                alias="estimated",
                name="Estimated",
                fields={
                    "intelligenceIndex": 28.3,
                    "intelligenceIndexIsEstimated": True,
                },
            ),
        ]
    )

    extraction = extract_intelligence_index_results(
        source_text,
        _alias_mapping(
            {"test/measured": ("measured",), "test/estimated": ("estimated",)}
        ),
    )

    assert [result.model_id for result in extraction.results] == ["test/measured"]
    assert extraction.unmapped_labels == ()


@pytest.mark.asyncio
async def test_artificial_analysis_reads_the_page_of_each_uncovered_model() -> None:
    def page(*models: tuple[str, float]) -> str:
        return _aa_source_text(
            [
                _aa_model(alias=slug, name=slug, fields={"critpt": score})
                for slug, score in models
            ]
        )

    # A model page carries its own model and that model's other settings.
    pages = {
        f"{MODEL_PAGE_URL}model-a": page(("model-a", 0.1), ("model-a-high", 0.2)),
        f"{MODEL_PAGE_URL}model-b": page(("model-b", 0.3)),
    }
    fetched: list[str] = []

    async def fetch(url: str) -> str | None:
        fetched.append(url)
        return pages.get(url)

    aliases = _alias_mapping(
        {
            "test/a": ("model-a", ("model-a-high", "high")),
            "test/b": ("model-b",),
            "test/gone": ("model-gone",),
        }
    )

    results = extract_critpt_results(
        await load_model_pages(fetch, aliases), aliases
    ).results

    assert {
        (result.model_id, result.thinking_level): result.score for result in results
    } == {
        ("test/a", "medium"): pytest.approx(10),
        ("test/a", "high"): pytest.approx(20),
        ("test/b", "medium"): pytest.approx(30),
    }
    assert f"{MODEL_PAGE_URL}model-a-high" not in fetched


def test_artificial_analysis_gdpval_extractor_uses_elo_points() -> None:
    results = extract_gdpval_results(AA_SOURCE_TEXT, AA_TEST_ALIASES).results

    by_model = {result.model_id: result for result in results}
    assert by_model["openai/gpt-5.5-pro"].score == 1810.5
    assert by_model["openai/gpt-5.6-sol"].score == 1769.29
    assert by_model["anthropic/claude-fable-5"].score == 1932.47


def test_artificial_analysis_omniscience_extractor_preserves_index_scores() -> None:
    results = extract_omniscience_results(AA_SOURCE_TEXT, AA_TEST_ALIASES).results

    by_model = {result.model_id: result for result in results}
    assert by_model["openai/gpt-5.5-pro"].score == 30.5
    assert by_model["openai/gpt-4.1-mini"].score == pytest.approx(-50.1333333333333)


def test_artificial_analysis_itbench_extractor_handles_sparse_scorecards() -> None:
    results = extract_itbench_results(AA_SOURCE_TEXT, AA_TEST_ALIASES).results

    by_model = {result.model_id: result for result in results}
    assert by_model["anthropic/claude-sonnet-4-6"].score == pytest.approx(
        46.6572504708098
    )
    assert by_model["anthropic/claude-sonnet-4-6"].row_name == (
        "Claude Sonnet 4.6 (max)"
    )
    assert "openai/gpt-5.5" not in by_model


@pytest.mark.asyncio
async def test_public_benchmark_service_syncs_global_eval_scores() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    fetch_client = FakeFetchClient(PUBLIC_SOURCE_BY_URL)
    fixture_configs = {
        eval_id: config
        for eval_id, config in PUBLIC_BENCHMARK_EVALS.items()
        if config.source_url in PUBLIC_SOURCE_BY_URL
        or config.id in AA_EVAL_IDS
        or config.source_id == "designarena"
    }
    service = PublicBenchmarkEvalService(fetch_client, configs=fixture_configs)
    try:
        async with session_factory() as session:
            results = await service.sync_all(session, strict=True)
            hil_eval = await session.get(Eval, HIL_EVAL_ID)
            mcp_eval = await session.get(Eval, MCP_ATLAS_EVAL_ID)
            refactoring_eval = await session.get(Eval, SWE_ATLAS_REFACTORING_EVAL_ID)
            tw_eval = await session.get(Eval, SWE_ATLAS_TW_EVAL_ID)
            aa_eval = await session.get(Eval, AA_CRITPT_EVAL_ID)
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
    assert by_result[HIL_EVAL_ID].score_count == 3
    # The API reads its source and catalog card from these stamped fields.
    hil_scores = [score for score in scores if score.eval_id == HIL_EVAL_ID]
    assert {score.metadata_json["source_id"] for score in hil_scores} == {"scale_ai"}
    assert {score.metadata_json["source_url"] for score in hil_scores} == {
        PUBLIC_BENCHMARK_EVALS[HIL_EVAL_ID].source_url
    }
    assert by_result[MCP_ATLAS_EVAL_ID].score_count == 2
    assert by_result[SWE_ATLAS_REFACTORING_EVAL_ID].score_count == 1
    assert by_result[SWE_ATLAS_TW_EVAL_ID].score_count == 1
    assert by_result[AA_CRITPT_EVAL_ID].score_count == 1
    assert by_result[AA_GDPVAL_EVAL_ID].score_count == 2
    assert by_result[AA_INTELLIGENCE_INDEX_EVAL_ID].score_count == 1
    assert by_result[AA_ITBENCH_EVAL_ID].score_count == 1
    assert by_result[AA_OMNISCIENCE_EVAL_ID].score_count == 1
    for eval_id in VALS_EVAL_IDS:
        assert by_result[eval_id].score_count == 1
    for eval_id in DESIGNARENA_EVAL_IDS:
        assert by_result[eval_id].score_count == 3
    # Evals that read model pages share one load of them.
    model_page_urls = [
        url for url in fetch_client.urls if url.startswith(MODEL_PAGE_URL)
    ]
    assert len(model_page_urls) == len(set(model_page_urls))
    # Every other eval fetches its own source; Vals AI pages need a second
    # fetch for their leaderboard JSON.
    assert len(fetch_client.urls) - len(model_page_urls) == sum(
        config.load_source is None for config in fixture_configs.values()
    ) + len(VALS_EVAL_IDS)
    eval_records = [
        hil_eval,
        mcp_eval,
        refactoring_eval,
        tw_eval,
        aa_eval,
        vals_eval,
    ]
    assert all(record is not None for record in eval_records)
    assert all(record.organization_id is None for record in eval_records if record)
    assert aa_eval.name == PUBLIC_BENCHMARK_EVALS[AA_CRITPT_EVAL_ID].name
    by_eval = {
        eval_id: [score for score in scores if score.eval_id == eval_id]
        for eval_id in (
            AA_CRITPT_EVAL_ID,
            HIL_EVAL_ID,
            MCP_ATLAS_EVAL_ID,
            VALS_LIVE_CODE_BENCH_EVAL_ID,
            SWE_ATLAS_REFACTORING_EVAL_ID,
            SWE_ATLAS_TW_EVAL_ID,
        )
    }
    assert [score.model_id for score in by_eval[SWE_ATLAS_REFACTORING_EVAL_ID]] == [
        "anthropic/claude-fable-5",
    ]
    assert [score.model_id for score in by_eval[MCP_ATLAS_EVAL_ID]] == [
        "anthropic/claude-fable-5",
        "openai/gpt-5.6-sol",
    ]
    assert [score.model_id for score in by_eval[VALS_LIVE_CODE_BENCH_EVAL_ID]] == [
        "openai/gpt-5.6-sol",
    ]
    assert [score.model_id for score in by_eval[AA_CRITPT_EVAL_ID]] == [
        "openai/gpt-5.6-sol",
    ]
    assert (
        by_eval[VALS_LIVE_CODE_BENCH_EVAL_ID][0].metadata_json["thinking_level"]
        == "xhigh"
    )
    assert (
        by_eval[VALS_LIVE_CODE_BENCH_EVAL_ID][0].metadata_json["cost_per_task_usd"]
        == 0.0123
    )
    assert by_eval[AA_CRITPT_EVAL_ID][0].metadata_json["cost_per_task_usd"] == 0.0456
    assert "cost_per_task_usd" not in by_eval[HIL_EVAL_ID][0].metadata_json


@pytest.mark.asyncio
async def test_public_benchmark_sync_imputes_cost_from_same_source_overlap() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    base = PUBLIC_BENCHMARK_EVALS[AA_CRITPT_EVAL_ID]

    def extraction(rows: tuple[PublicBenchmarkResult, ...]):
        return lambda _source, _aliases: PublicBenchmarkExtraction(results=rows)

    def row(model: str, cost: float | None) -> PublicBenchmarkResult:
        return PublicBenchmarkResult(model, 50, model, None, "high", cost)

    target = replace(
        base,
        id="evl_public_cost_target",
        source_url="https://example.test/target",
        extractor=extraction(
            (row("model/a", 2), row("model/b", 4), row("model/c", None))
        ),
    )
    reference = replace(
        base,
        id="evl_public_cost_reference",
        source_url="https://example.test/reference",
        extractor=extraction((row("model/a", 1), row("model/b", 2), row("model/c", 3))),
    )
    sparse = replace(
        base,
        id="evl_public_cost_sparse",
        source_url="https://example.test/sparse",
        extractor=extraction((row("model/a", 1), row("model/c", None))),
    )
    unrelated = replace(
        base,
        id="evl_public_cost_unrelated",
        source_id="other",
        source_url="https://example.test/unrelated",
        extractor=extraction((row("model/a", None),)),
    )
    service = PublicBenchmarkEvalService(
        FakeFetchClient("unused"),
        configs={
            config.id: config for config in (target, reference, sparse, unrelated)
        },
    )
    try:
        async with session_factory() as session:
            await service.sync_all(session, strict=True)
            scores = (await session.execute(select(EvalScore))).scalars().all()
            by_key = {
                (score.eval_id, score.model_id): score.metadata_json for score in scores
            }
            assert by_key[(target.id, "model/c")]["cost_per_task_usd"] == 6
            assert by_key[(target.id, "model/c")]["cost_per_task_estimated"] is True
            assert by_key[(target.id, "model/a")]["cost_per_task_estimated"] is False
            assert "cost_per_task_usd" not in by_key[(sparse.id, "model/c")]
            assert "cost_per_task_usd" not in by_key[(unrelated.id, "model/a")]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_public_benchmark_service_marks_missing_rows_inactive() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    mcp_only_configs = {MCP_ATLAS_EVAL_ID: PUBLIC_BENCHMARK_EVALS[MCP_ATLAS_EVAL_ID]}
    service = PublicBenchmarkEvalService(
        FakeFetchClient(MCP_ATLAS_SOURCE_TEXT), configs=mcp_only_configs
    )
    try:
        async with session_factory() as session:
            await service.sync_all(session, strict=True)
            second_source_text = _scale_source_text(
                [
                    entry
                    for entry in MCP_ATLAS_ENTRIES
                    if entry["model"] != "GPT 5.6 Sol (mcp-atlas)"
                ]
            )
            service = PublicBenchmarkEvalService(
                FakeFetchClient(second_source_text), configs=mcp_only_configs
            )
            results = await service.sync_all(session, strict=True)
            scores = list(
                (
                    await session.execute(
                        select(EvalScore).where(EvalScore.eval_id == MCP_ATLAS_EVAL_ID)
                    )
                ).scalars()
            )
    finally:
        await engine.dispose()

    by_model = {score.model_id: score for score in scores}
    assert results[0].inactive_score_count == 1
    assert by_model["openai/gpt-5.6-sol"].metadata_json["sync_status"] == "inactive"


@pytest.mark.asyncio
async def test_public_benchmark_service_sync_and_config_validation() -> None:
    unmapped_source_text = _scale_source_text(
        [
            {
                "model": "no-match-model",
                "score": 1.0,
                "createdAt": "2025-01-01T00:00:00.000Z",
            }
        ]
    )
    config = PUBLIC_ONLY_CONFIGS[HIL_EVAL_ID]
    service = PublicBenchmarkEvalService(
        FakeFetchClient(unmapped_source_text), configs={HIL_EVAL_ID: config}
    )
    engine, session_factory = await _build_sqlite_engine_and_factory()
    try:
        async with session_factory() as session:
            (result,) = await service.sync_all(session)
            eval_record = await session.get(Eval, HIL_EVAL_ID)
    finally:
        await engine.dispose()

    assert result.skipped is False
    assert result.score_count == 0
    assert eval_record is not None
    assert eval_record.deleted_at is None

    with pytest.raises(BenchmarkSyncError, match="blank required"):
        benchmark_service._validate_config(replace(config, name=" "))
    with pytest.raises(BenchmarkSyncError, match="invalid score range"):
        benchmark_service._validate_config(replace(config, min_score=1, max_score=1))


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
async def test_public_benchmark_strict_sync_skips_unreachable_sources() -> None:
    reachable = PUBLIC_BENCHMARK_EVALS[HIL_EVAL_ID]
    unreachable = replace(
        reachable,
        id="evl_public_unreachable_benchmark",
        source_url="https://example.test/forbidden",
    )
    service = PublicBenchmarkEvalService(
        FakeFetchClient({reachable.source_url: HIL_SOURCE_TEXT}),
        configs={reachable.id: reachable, unreachable.id: unreachable},
    )
    engine, session_factory = await _build_sqlite_engine_and_factory()
    try:
        async with session_factory() as session:
            results = await service.sync_all(session, strict=True)
            synced_ids = set(
                (await session.execute(select(EvalScore.eval_id))).scalars()
            )
    finally:
        await engine.dispose()

    by_id = {result.eval_id: result for result in results}
    assert by_id[unreachable.id].skipped is True
    assert by_id[unreachable.id].error == "fetch_failed"
    assert by_id[reachable.id].skipped is False
    assert synced_ids == {reachable.id}


@pytest.mark.asyncio
async def test_public_benchmark_service_sanitizes_size_limit_errors() -> None:
    class OversizedFetchClient:
        async def fetch_text(
            self,
            url: str,
            *,
            max_bytes: int,
            timeout_seconds: float,
            request: object | None = None,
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
        FakeFetchClient(source_text), configs=REQUIRED_PUBLIC_ONLY_CONFIGS
    )
    engine, session_factory = await _build_sqlite_engine_and_factory()
    try:
        async with session_factory() as session:
            results = await service.sync_all(session)
    finally:
        await engine.dispose()

    assert results[0].skipped is True
    assert results[0].error == "sync_failed"
    assert results[0].unmapped_labels == ("unmapped-model",)


@pytest.mark.asyncio
async def test_public_benchmark_strict_sync_fails_on_malformed_extraction() -> None:
    source_text = (
        'self.__next_f.push([1,"\\"entries\\":'
        + json.dumps([{"model": "unmapped-model", "score": 1}]).replace('"', '\\"')
        + ',\\"colorConfig\\":[]"])'
    )
    service = PublicBenchmarkEvalService(
        FakeFetchClient(source_text), configs=REQUIRED_PUBLIC_ONLY_CONFIGS
    )
    engine, session_factory = await _build_sqlite_engine_and_factory()
    try:
        async with session_factory() as session:
            with pytest.raises(
                BenchmarkSyncError, match="produced no mapped"
            ) as exc_info:
                await service.sync_all(session, strict=True)
    finally:
        await engine.dispose()

    assert exc_info.value.unmapped_labels == ("unmapped-model",)


@pytest.mark.asyncio
async def test_public_benchmark_service_hides_disabled_config() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    try:
        async with session_factory() as session:
            await PublicBenchmarkEvalService(
                FakeFetchClient(HIL_SOURCE_TEXT),
                configs=PUBLIC_ONLY_CONFIGS,
            ).sync_all(session, strict=True)
            disabled_config = replace(PUBLIC_ONLY_CONFIGS[HIL_EVAL_ID], enabled=False)
            fetch_client = FakeFetchClient(HIL_SOURCE_TEXT)
            results = await PublicBenchmarkEvalService(
                fetch_client, configs={HIL_EVAL_ID: disabled_config}
            ).sync_all(session, strict=True)
            eval_record = await session.get(Eval, HIL_EVAL_ID)
    finally:
        await engine.dispose()

    assert results[0].eval_id == HIL_EVAL_ID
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
                FakeFetchClient(HIL_SOURCE_TEXT),
                configs=PUBLIC_ONLY_CONFIGS,
            ).sync_all(session, strict=True)
            fetch_client = FakeFetchClient(HIL_SOURCE_TEXT)
            results = await PublicBenchmarkEvalService(
                fetch_client, configs={}
            ).sync_all(session, strict=True)
            eval_record = await session.get(Eval, HIL_EVAL_ID)
    finally:
        await engine.dispose()

    assert results[0].eval_id == HIL_EVAL_ID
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
                FakeFetchClient(HIL_SOURCE_TEXT),
                configs=PUBLIC_ONLY_CONFIGS,
            ).sync_all(session, strict=True)
            disabled_config = replace(PUBLIC_ONLY_CONFIGS[HIL_EVAL_ID], enabled=False)
            await PublicBenchmarkEvalService(
                FakeFetchClient(HIL_SOURCE_TEXT),
                configs={HIL_EVAL_ID: disabled_config},
            ).sync_all(session, strict=True)
            results = await PublicBenchmarkEvalService(
                FakeFetchClient(HIL_SOURCE_TEXT),
                configs=PUBLIC_ONLY_CONFIGS,
            ).sync_all(session, strict=True)
            eval_record = await session.get(Eval, HIL_EVAL_ID)
    finally:
        await engine.dispose()

    assert results[0].eval_id == HIL_EVAL_ID
    assert results[0].skipped is False
    assert eval_record is not None
    assert eval_record.deleted_at is None


@pytest.mark.asyncio
async def test_public_benchmark_strict_sync_does_not_partially_apply_config() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    try:
        async with session_factory() as session:
            await PublicBenchmarkEvalService(
                FakeFetchClient(HIL_SOURCE_TEXT),
                configs=PUBLIC_ONLY_CONFIGS,
            ).sync_all(session, strict=True)
            disabled_config = replace(PUBLIC_ONLY_CONFIGS[HIL_EVAL_ID], enabled=False)
            failing_config = replace(
                REQUIRED_PUBLIC_ONLY_CONFIGS[HIL_EVAL_ID],
                id="evl_public_failing_benchmark",
                enabled=True,
            )
            with pytest.raises(BenchmarkSyncError):
                await PublicBenchmarkEvalService(
                    FakeFetchClient("not a leaderboard"),
                    configs={
                        HIL_EVAL_ID: disabled_config,
                        failing_config.id: failing_config,
                    },
                ).sync_all(session, strict=True)
            eval_record = await session.get(Eval, HIL_EVAL_ID)
    finally:
        await engine.dispose()

    assert eval_record is not None
    assert eval_record.deleted_at is None


def _selfbench_setting(
    setting_id: str, label: str, accuracy: object, cost: object
) -> dict[str, object]:
    _, harness, level = setting_id.split("|")
    return {
        "id": setting_id,
        "model": {"label": label},
        "harness": harness,
        "reasoningLevel": level,
        "accuracy": accuracy,
        "costPerTaskUsd": cost,
    }


SELFBENCH_SOURCE_TEXT = json.dumps(
    {
        "lines": [
            {
                "release": {
                    "publisher": {"login": "someone-else"},
                    "releasedAt": "2026-10-01T00:00:00.000Z",
                    "settings": [
                        _selfbench_setting(
                            "gpt-6-luna|codex|high", "GPT-6 Luna", 99.0, 0.01
                        )
                    ],
                }
            },
            {
                "release": {
                    "publisher": {"login": "mupt-ai"},
                    "releasedAt": "2026-10-04T18:11:34.223Z",
                    "settings": [
                        _selfbench_setting(
                            "gpt-6-luna|codex|high", "GPT-6 Luna", 51.2, 0.0242
                        ),
                        _selfbench_setting(
                            "claude-opus-5-5|claude-code|low",
                            "Claude Opus 5.5",
                            76.4,
                            0.58,
                        ),
                        _selfbench_setting("glm-5.3|codex|high", "GLM 5.3", 60.0, 1.3),
                        _selfbench_setting("kimi-k3|pi|high", "Kimi K3", None, 1.2),
                    ],
                }
            },
        ]
    }
)


def test_selfbench_extractor_reads_the_configured_publishers_release() -> None:
    aliases = _alias_mapping(
        {
            "openai/gpt-6-luna": (("gpt-6-luna|codex|high", "high"),),
            "anthropic/claude-opus-5-5": (("claude-opus-5-5|claude-code|low", "low"),),
            "moonshotai/Kimi-K3": (("kimi-k3|pi|high", "high"),),
        }
    )

    extraction = extract_selfbench_results(
        SELFBENCH_SOURCE_TEXT, aliases, publisher="mupt-ai"
    )

    assert extraction.results == (
        PublicBenchmarkResult(
            model_id="openai/gpt-6-luna",
            score=51.2,
            row_name="GPT-6 Luna (codex, high)",
            date="2026-10-04",
            thinking_level="high",
            cost_per_task=0.0242,
        ),
        PublicBenchmarkResult(
            model_id="anthropic/claude-opus-5-5",
            score=76.4,
            row_name="Claude Opus 5.5 (claude-code, low)",
            date="2026-10-04",
            thinking_level="low",
            cost_per_task=0.58,
        ),
    )
    assert extraction.unmapped_labels == ("glm-5.3|codex|high",)
    assert extraction.dropped_labels == ("kimi-k3|pi|high",)
    assert extract_selfbench_results(
        SELFBENCH_SOURCE_TEXT, aliases, publisher="nobody"
    ) == PublicBenchmarkExtraction(results=())


def test_selfbench_maps_both_reviewed_haiku_5_5_claude_code_efforts() -> None:
    aliases = resolve_model_mapping(
        load_model_mapping_index(),
        source_id="selfbench",
        eval_id="evl_public_selfbench_getsentry_sentry",
    )
    source_text = json.dumps(
        {
            "lines": [
                {
                    "release": {
                        "publisher": {"login": "mupt-ai"},
                        "releasedAt": "2026-10-15T00:00:00Z",
                        "settings": [
                            _selfbench_setting(
                                "claude-haiku-5-5|claude-code|high",
                                "Claude Haiku 5.5",
                                72.34,
                                0.33168,
                            ),
                            _selfbench_setting(
                                "claude-haiku-5-5|claude-code|low",
                                "Claude Haiku 5.5",
                                78.72,
                                0.12904,
                            ),
                            _selfbench_setting(
                                "claude-haiku-5-5|pi|high", "Claude Haiku 5.5", 70, 0.1
                            ),
                        ],
                    }
                }
            ]
        }
    )
    extraction = extract_selfbench_results(source_text, aliases, publisher="mupt-ai")
    assert {
        (r.model_id, r.thinking_level): (r.score, r.cost_per_task)
        for r in extraction.results
    } == {
        ("anthropic/claude-haiku-5-5", "high"): (72.34, 0.33168),
        ("anthropic/claude-haiku-5-5", "low"): (78.72, 0.12904),
    }
    assert extraction.unmapped_labels == ("claude-haiku-5-5|pi|high",)


@pytest.mark.asyncio
async def test_selfbench_sync_reads_the_public_results_api() -> None:
    config = PUBLIC_BENCHMARK_EVALS["evl_public_selfbench_getsentry_sentry"]
    fetch_client = FakeFetchClient(
        {
            "https://selfbench.dev/api/public/results/getsentry/sentry": (
                SELFBENCH_SOURCE_TEXT
            )
        }
    )
    service = PublicBenchmarkEvalService(fetch_client, configs={config.id: config})
    engine, session_factory = await _build_sqlite_engine_and_factory()
    try:
        async with session_factory() as session:
            (result,) = await service.sync_all(session)
            eval_record = await session.get(Eval, config.id)
            scores = list(
                (
                    await session.execute(
                        select(EvalScore).where(EvalScore.eval_id == config.id)
                    )
                ).scalars()
            )
    finally:
        await engine.dispose()

    assert eval_record is not None
    assert eval_record.name == "getsentry/sentry"
    assert config.source_url == "https://selfbench.dev/getsentry/sentry"
    assert result.score_count == 2
    by_model = {score.model_id: score for score in scores}
    assert by_model["openai/gpt-6-luna"].score == 51.2
    assert by_model["openai/gpt-6-luna"].metadata_json["thinking_level"] == "high"
    assert by_model["openai/gpt-6-luna"].metadata_json["cost_per_task_usd"] == 0.0242
    assert (
        by_model["openai/gpt-6-luna"].metadata_json["cost_per_task_estimated"] is False
    )
    assert (
        by_model["anthropic/claude-opus-5-5"].metadata_json["thinking_level"] == "low"
    )
