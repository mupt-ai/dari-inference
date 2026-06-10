"""Registry for supported public benchmark evals."""

from __future__ import annotations

from agent_host.application.public_benchmark_evals.types import (
    PublicBenchmarkEvalConfig,
)

from .hil.extractor import extract_results as extract_hil_results
from .mcp_atlas.extractor import extract_results as extract_mcp_atlas_results
from .swe_bench_pro_private.extractor import (
    extract_results as extract_swe_bench_pro_private_results,
)
from .swe_bench_pro_public.extractor import (
    extract_results as extract_swe_bench_pro_public_results,
)
from .swe_atlas_qna.extractor import extract_results as extract_swe_atlas_qna_results
from .swe_atlas_refactoring.extractor import (
    extract_results as extract_swe_atlas_refactoring_results,
)
from .swe_atlas_tw.extractor import extract_results as extract_swe_atlas_tw_results

SCALE_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
SCALE_TIMEOUT_SECONDS = 10.0

SWE_BENCH_PRO_PUBLIC_EVAL_ID = "evl_public_swe_bench_pro_public"
SWE_BENCH_PRO_PUBLIC_SOURCE_URL = (
    "https://labs.scale.com/leaderboard/swe_bench_pro_public"
)
SWE_BENCH_PRO_PRIVATE_EVAL_ID = "evl_public_swe_bench_pro_private"
SWE_BENCH_PRO_PRIVATE_SOURCE_URL = (
    "https://labs.scale.com/leaderboard/swe_bench_pro_private"
)
SWE_ATLAS_REFACTORING_EVAL_ID = "evl_public_swe_atlas_refactoring"
SWE_ATLAS_REFACTORING_SOURCE_URL = (
    "https://labs.scale.com/leaderboard/sweatlas-refactoring"
)
SWE_ATLAS_TW_EVAL_ID = "evl_public_swe_atlas_tw"
SWE_ATLAS_TW_SOURCE_URL = "https://labs.scale.com/leaderboard/sweatlas-tw"
SWE_ATLAS_QNA_EVAL_ID = "evl_public_swe_atlas_qna"
SWE_ATLAS_QNA_SOURCE_URL = "https://labs.scale.com/leaderboard/sweatlas-qna"
HIL_EVAL_ID = "evl_public_hil"
HIL_SOURCE_URL = "https://labs.scale.com/leaderboard/hil"
MCP_ATLAS_EVAL_ID = "evl_public_mcp_atlas"
MCP_ATLAS_SOURCE_URL = "https://labs.scale.com/leaderboard/mcp_atlas"

PUBLIC_BENCHMARK_EVALS: dict[str, PublicBenchmarkEvalConfig] = {
    HIL_EVAL_ID: PublicBenchmarkEvalConfig(
        id=HIL_EVAL_ID,
        name="HiL-Bench",
        description="Scale HiL-Bench scores.",
        min_score=0,
        max_score=100,
        source_name="Scale AI",
        source_url=HIL_SOURCE_URL,
        harness="Scale HiL-Bench leaderboard",
        extractor=extract_hil_results,
        max_response_bytes=SCALE_MAX_RESPONSE_BYTES,
        timeout_seconds=SCALE_TIMEOUT_SECONDS,
        enabled=True,
    ),
    MCP_ATLAS_EVAL_ID: PublicBenchmarkEvalConfig(
        id=MCP_ATLAS_EVAL_ID,
        name="MCP Atlas",
        description="Scale MCP Atlas scores.",
        min_score=0,
        max_score=100,
        source_name="Scale AI",
        source_url=MCP_ATLAS_SOURCE_URL,
        harness="Scale MCP Atlas leaderboard",
        extractor=extract_mcp_atlas_results,
        max_response_bytes=SCALE_MAX_RESPONSE_BYTES,
        timeout_seconds=SCALE_TIMEOUT_SECONDS,
        enabled=True,
    ),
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
        max_response_bytes=SCALE_MAX_RESPONSE_BYTES,
        timeout_seconds=SCALE_TIMEOUT_SECONDS,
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
        max_response_bytes=SCALE_MAX_RESPONSE_BYTES,
        timeout_seconds=SCALE_TIMEOUT_SECONDS,
        enabled=True,
    ),
    SWE_ATLAS_QNA_EVAL_ID: PublicBenchmarkEvalConfig(
        id=SWE_ATLAS_QNA_EVAL_ID,
        name="SWE Atlas - Codebase QnA",
        description="Scale SWE Atlas codebase QnA scores.",
        min_score=0,
        max_score=100,
        source_name="Scale AI",
        source_url=SWE_ATLAS_QNA_SOURCE_URL,
        harness="Scale SWE Atlas Codebase QnA leaderboard",
        extractor=extract_swe_atlas_qna_results,
        max_response_bytes=SCALE_MAX_RESPONSE_BYTES,
        timeout_seconds=SCALE_TIMEOUT_SECONDS,
        enabled=True,
    ),
    SWE_ATLAS_REFACTORING_EVAL_ID: PublicBenchmarkEvalConfig(
        id=SWE_ATLAS_REFACTORING_EVAL_ID,
        name="SWE Atlas - Refactoring",
        description="Scale SWE Atlas refactoring scores.",
        min_score=0,
        max_score=100,
        source_name="Scale AI",
        source_url=SWE_ATLAS_REFACTORING_SOURCE_URL,
        harness="Scale SWE Atlas Refactoring leaderboard",
        extractor=extract_swe_atlas_refactoring_results,
        max_response_bytes=SCALE_MAX_RESPONSE_BYTES,
        timeout_seconds=SCALE_TIMEOUT_SECONDS,
        enabled=True,
    ),
    SWE_ATLAS_TW_EVAL_ID: PublicBenchmarkEvalConfig(
        id=SWE_ATLAS_TW_EVAL_ID,
        name="SWE Atlas - Test Writing",
        description="Scale SWE Atlas test writing scores.",
        min_score=0,
        max_score=100,
        source_name="Scale AI",
        source_url=SWE_ATLAS_TW_SOURCE_URL,
        harness="Scale SWE Atlas Test Writing leaderboard",
        extractor=extract_swe_atlas_tw_results,
        max_response_bytes=SCALE_MAX_RESPONSE_BYTES,
        timeout_seconds=SCALE_TIMEOUT_SECONDS,
        enabled=True,
    ),
}
