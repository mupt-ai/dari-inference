"""Registry for supported public benchmark evals."""

from __future__ import annotations

from agent_host.application.public_benchmark_evals.types import (
    PublicBenchmarkEvalConfig,
)

from .swe_bench.extractor import extract_results as extract_swe_bench_results

SWE_BENCH_EVAL_ID = "evl_public_swe_bench_verified"
SWE_BENCH_SOURCE_URL = (
    "https://raw.githubusercontent.com/SWE-bench/swe-bench.github.io/"
    "master/data/leaderboards.json"
)
SWE_BENCH_MAX_RESPONSE_BYTES = 10 * 1024 * 1024
SWE_BENCH_TIMEOUT_SECONDS = 10.0

PUBLIC_BENCHMARK_EVALS: dict[str, PublicBenchmarkEvalConfig] = {
    SWE_BENCH_EVAL_ID: PublicBenchmarkEvalConfig(
        id=SWE_BENCH_EVAL_ID,
        name="SWE-bench Verified",
        description="SWE-bench Verified scores using the mini-SWE-agent scaffold.",
        min_score=0,
        max_score=100,
        source_name="SWE-bench",
        source_url=SWE_BENCH_SOURCE_URL,
        harness="mini-SWE-agent",
        extractor=extract_swe_bench_results,
        max_response_bytes=SWE_BENCH_MAX_RESPONSE_BYTES,
        timeout_seconds=SWE_BENCH_TIMEOUT_SECONDS,
        enabled=True,
    ),
}
