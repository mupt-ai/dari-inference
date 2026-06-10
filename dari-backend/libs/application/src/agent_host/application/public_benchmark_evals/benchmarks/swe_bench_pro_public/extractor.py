"""Scale SWE-Bench Pro public dataset extraction."""

from __future__ import annotations

from agent_host.application.public_benchmark_evals.benchmarks.scale_leaderboard import (
    extract_scale_leaderboard_results,
)
from agent_host.application.public_benchmark_evals.types import (
    PublicBenchmarkResult,
)

from .model_aliases import SWE_BENCH_PRO_PUBLIC_MODEL_ALIASES


def extract_results(source_text: str) -> tuple[PublicBenchmarkResult, ...]:
    return extract_scale_leaderboard_results(
        source_text, SWE_BENCH_PRO_PUBLIC_MODEL_ALIASES
    )
