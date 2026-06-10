"""Scale AI benchmark extraction."""

from __future__ import annotations

from agent_host.application.public_benchmark_evals.benchmarks.scale_leaderboard import (
    extract_scale_leaderboard_results,
)
from agent_host.application.public_benchmark_evals.types import PublicBenchmarkResult

from .model_aliases import (
    HIL_MODEL_ALIASES,
    MCP_ATLAS_MODEL_ALIASES,
    SWE_ATLAS_QNA_MODEL_ALIASES,
    SWE_ATLAS_REFACTORING_MODEL_ALIASES,
    SWE_ATLAS_TW_MODEL_ALIASES,
    SWE_BENCH_PRO_PRIVATE_MODEL_ALIASES,
    SWE_BENCH_PRO_PUBLIC_MODEL_ALIASES,
)


def extract_hil_results(source_text: str) -> tuple[PublicBenchmarkResult, ...]:
    return extract_scale_leaderboard_results(source_text, HIL_MODEL_ALIASES)


def extract_mcp_atlas_results(source_text: str) -> tuple[PublicBenchmarkResult, ...]:
    return extract_scale_leaderboard_results(source_text, MCP_ATLAS_MODEL_ALIASES)


def extract_swe_bench_pro_private_results(
    source_text: str,
) -> tuple[PublicBenchmarkResult, ...]:
    return extract_scale_leaderboard_results(
        source_text, SWE_BENCH_PRO_PRIVATE_MODEL_ALIASES
    )


def extract_swe_bench_pro_public_results(
    source_text: str,
) -> tuple[PublicBenchmarkResult, ...]:
    return extract_scale_leaderboard_results(
        source_text, SWE_BENCH_PRO_PUBLIC_MODEL_ALIASES
    )


def extract_swe_atlas_qna_results(
    source_text: str,
) -> tuple[PublicBenchmarkResult, ...]:
    return extract_scale_leaderboard_results(source_text, SWE_ATLAS_QNA_MODEL_ALIASES)


def extract_swe_atlas_refactoring_results(
    source_text: str,
) -> tuple[PublicBenchmarkResult, ...]:
    return extract_scale_leaderboard_results(
        source_text, SWE_ATLAS_REFACTORING_MODEL_ALIASES
    )


def extract_swe_atlas_tw_results(
    source_text: str,
) -> tuple[PublicBenchmarkResult, ...]:
    return extract_scale_leaderboard_results(source_text, SWE_ATLAS_TW_MODEL_ALIASES)

