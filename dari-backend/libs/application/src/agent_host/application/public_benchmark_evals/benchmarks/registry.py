"""Registry for supported public benchmark evals."""

from __future__ import annotations

from agent_host.application.public_benchmark_evals.types import (
    PublicBenchmarkEvalConfig,
)

from .swe_bench_pro_private.extractor import (
    extract_results as extract_swe_bench_pro_private_results,
)
from .swe_bench_pro_public.extractor import (
    extract_results as extract_swe_bench_pro_public_results,
)

SWE_BENCH_PRO_PUBLIC_EVAL_ID = "evl_public_swe_bench_pro_public"
SWE_BENCH_PRO_PUBLIC_SOURCE_URL = (
    "https://labs.scale.com/leaderboard/swe_bench_pro_public"
)
SWE_BENCH_PRO_PUBLIC_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
SWE_BENCH_PRO_PUBLIC_TIMEOUT_SECONDS = 10.0
SWE_BENCH_PRO_PRIVATE_EVAL_ID = "evl_public_swe_bench_pro_private"
SWE_BENCH_PRO_PRIVATE_SOURCE_URL = (
    "https://labs.scale.com/leaderboard/swe_bench_pro_private"
)
SWE_BENCH_PRO_PRIVATE_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
SWE_BENCH_PRO_PRIVATE_TIMEOUT_SECONDS = 10.0

PUBLIC_BENCHMARK_EVALS: dict[str, PublicBenchmarkEvalConfig] = {
    SWE_BENCH_PRO_PRIVATE_EVAL_ID: PublicBenchmarkEvalConfig(
        id=SWE_BENCH_PRO_PRIVATE_EVAL_ID,
        name="SWE-Bench Pro Private",
        description="Scale SWE-Bench Pro private-set resolve rates.",
        min_score=0,
        max_score=100,
        source_name="Scale AI",
        source_url=SWE_BENCH_PRO_PRIVATE_SOURCE_URL,
        harness="Scale SWE-Bench Pro private leaderboard",
        extractor=extract_swe_bench_pro_private_results,
        max_response_bytes=SWE_BENCH_PRO_PRIVATE_MAX_RESPONSE_BYTES,
        timeout_seconds=SWE_BENCH_PRO_PRIVATE_TIMEOUT_SECONDS,
        enabled=True,
    ),
    SWE_BENCH_PRO_PUBLIC_EVAL_ID: PublicBenchmarkEvalConfig(
        id=SWE_BENCH_PRO_PUBLIC_EVAL_ID,
        name="SWE-Bench Pro Public",
        description="Scale SWE-Bench Pro public-set resolve rates.",
        min_score=0,
        max_score=100,
        source_name="Scale AI",
        source_url=SWE_BENCH_PRO_PUBLIC_SOURCE_URL,
        harness="Scale SWE-Bench Pro public leaderboard",
        extractor=extract_swe_bench_pro_public_results,
        max_response_bytes=SWE_BENCH_PRO_PUBLIC_MAX_RESPONSE_BYTES,
        timeout_seconds=SWE_BENCH_PRO_PUBLIC_TIMEOUT_SECONDS,
        enabled=True,
    ),
}
