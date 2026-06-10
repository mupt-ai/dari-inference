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
from .vals_ai.extractor import extract_results as extract_vals_ai_results

SCALE_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
SCALE_TIMEOUT_SECONDS = 10.0
VALS_AI_MAX_RESPONSE_BYTES = 6 * 1024 * 1024
VALS_AI_TIMEOUT_SECONDS = 10.0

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
VALS_CORP_FIN_V2_EVAL_ID = "evl_public_vals_corp_fin_v2"
VALS_CORP_FIN_V2_SOURCE_URL = "https://www.vals.ai/benchmarks/corp_fin_v2"
VALS_GPQA_EVAL_ID = "evl_public_vals_gpqa"
VALS_GPQA_SOURCE_URL = "https://www.vals.ai/benchmarks/gpqa"
VALS_LIVE_CODE_BENCH_EVAL_ID = "evl_public_vals_live_code_bench"
VALS_LIVE_CODE_BENCH_SOURCE_URL = "https://www.vals.ai/benchmarks/lcb"
VALS_MMLU_PRO_EVAL_ID = "evl_public_vals_mmlu_pro"
VALS_MMLU_PRO_SOURCE_URL = "https://www.vals.ai/benchmarks/mmlu_pro"
VALS_MEDCODE_EVAL_ID = "evl_public_vals_medcode"
VALS_MEDCODE_SOURCE_URL = "https://www.vals.ai/benchmarks/medcode"
VALS_MEDSCRIBE_EVAL_ID = "evl_public_vals_medscribe"
VALS_MEDSCRIBE_SOURCE_URL = "https://www.vals.ai/benchmarks/medscribe"
VALS_TAX_EVAL_V2_EVAL_ID = "evl_public_vals_tax_eval_v2"
VALS_TAX_EVAL_V2_SOURCE_URL = "https://www.vals.ai/benchmarks/tax_eval_v2"
VALS_LEGAL_BENCH_EVAL_ID = "evl_public_vals_legal_bench"
VALS_LEGAL_BENCH_SOURCE_URL = "https://www.vals.ai/benchmarks/legal_bench"
VALS_MMMU_PRO_EVAL_ID = "evl_public_vals_mmmu_pro"
VALS_MMMU_PRO_SOURCE_URL = "https://www.vals.ai/benchmarks/mmmu"
VALS_MORTGAGE_TAX_EVAL_ID = "evl_public_vals_mortgage_tax"
VALS_MORTGAGE_TAX_SOURCE_URL = "https://www.vals.ai/benchmarks/mortgage_tax"
VALS_SWE_BENCH_VERIFIED_EVAL_ID = "evl_public_vals_swe_bench_verified"
VALS_SWE_BENCH_VERIFIED_SOURCE_URL = "https://www.vals.ai/benchmarks/swebench"
VALS_VIBE_CODE_BENCH_EVAL_ID = "evl_public_vals_vibe_code_bench"
VALS_VIBE_CODE_BENCH_SOURCE_URL = "https://www.vals.ai/benchmarks/vibe-code"
VALS_TERMINAL_BENCH_2_1_EVAL_ID = "evl_public_vals_terminal_bench_2_1"
VALS_TERMINAL_BENCH_2_1_SOURCE_URL = "https://www.vals.ai/benchmarks/terminal-bench-2-1"
VALS_FINANCE_AGENT_V2_EVAL_ID = "evl_public_vals_finance_agent_v2"
VALS_FINANCE_AGENT_V2_SOURCE_URL = "https://www.vals.ai/benchmarks/fabv2"

PUBLIC_BENCHMARK_EVALS: dict[str, PublicBenchmarkEvalConfig] = {
    HIL_EVAL_ID: PublicBenchmarkEvalConfig(
        id=HIL_EVAL_ID,
        name="HiL-Bench",
        description="HiL-Bench scores.",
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
        description="MCP Atlas scores.",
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
        description="SWE-Bench Pro private-set resolve rates.",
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
        description="SWE-Bench Pro public-set resolve rates.",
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
        description="SWE Atlas codebase QnA scores.",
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
        description="SWE Atlas refactoring scores.",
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
        description="SWE Atlas test writing scores.",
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
    VALS_CORP_FIN_V2_EVAL_ID: PublicBenchmarkEvalConfig(
        id=VALS_CORP_FIN_V2_EVAL_ID,
        name="CorpFin v2",
        description="CorpFin v2 scores.",
        min_score=0,
        max_score=100,
        source_name="Vals AI",
        source_url=VALS_CORP_FIN_V2_SOURCE_URL,
        harness="Vals AI CorpFin v2 leaderboard",
        extractor=extract_vals_ai_results,
        max_response_bytes=VALS_AI_MAX_RESPONSE_BYTES,
        timeout_seconds=VALS_AI_TIMEOUT_SECONDS,
        enabled=True,
    ),
    VALS_FINANCE_AGENT_V2_EVAL_ID: PublicBenchmarkEvalConfig(
        id=VALS_FINANCE_AGENT_V2_EVAL_ID,
        name="Finance Agent v2",
        description="Finance Agent v2 scores.",
        min_score=0,
        max_score=100,
        source_name="Vals AI",
        source_url=VALS_FINANCE_AGENT_V2_SOURCE_URL,
        harness="Vals AI Finance Agent v2 leaderboard",
        extractor=extract_vals_ai_results,
        max_response_bytes=VALS_AI_MAX_RESPONSE_BYTES,
        timeout_seconds=VALS_AI_TIMEOUT_SECONDS,
        enabled=True,
    ),
    VALS_GPQA_EVAL_ID: PublicBenchmarkEvalConfig(
        id=VALS_GPQA_EVAL_ID,
        name="GPQA Diamond",
        description="GPQA Diamond scores.",
        min_score=0,
        max_score=100,
        source_name="Vals AI",
        source_url=VALS_GPQA_SOURCE_URL,
        harness="Vals AI GPQA Diamond leaderboard",
        extractor=extract_vals_ai_results,
        max_response_bytes=VALS_AI_MAX_RESPONSE_BYTES,
        timeout_seconds=VALS_AI_TIMEOUT_SECONDS,
        enabled=True,
    ),
    VALS_LEGAL_BENCH_EVAL_ID: PublicBenchmarkEvalConfig(
        id=VALS_LEGAL_BENCH_EVAL_ID,
        name="LegalBench",
        description="LegalBench scores.",
        min_score=0,
        max_score=100,
        source_name="Vals AI",
        source_url=VALS_LEGAL_BENCH_SOURCE_URL,
        harness="Vals AI LegalBench leaderboard",
        extractor=extract_vals_ai_results,
        max_response_bytes=VALS_AI_MAX_RESPONSE_BYTES,
        timeout_seconds=VALS_AI_TIMEOUT_SECONDS,
        enabled=True,
    ),
    VALS_LIVE_CODE_BENCH_EVAL_ID: PublicBenchmarkEvalConfig(
        id=VALS_LIVE_CODE_BENCH_EVAL_ID,
        name="LiveCodeBench",
        description="LiveCodeBench scores.",
        min_score=0,
        max_score=100,
        source_name="Vals AI",
        source_url=VALS_LIVE_CODE_BENCH_SOURCE_URL,
        harness="Vals AI LiveCodeBench leaderboard",
        extractor=extract_vals_ai_results,
        max_response_bytes=VALS_AI_MAX_RESPONSE_BYTES,
        timeout_seconds=VALS_AI_TIMEOUT_SECONDS,
        enabled=True,
    ),
    VALS_MEDCODE_EVAL_ID: PublicBenchmarkEvalConfig(
        id=VALS_MEDCODE_EVAL_ID,
        name="MedCode",
        description="MedCode scores.",
        min_score=0,
        max_score=100,
        source_name="Vals AI",
        source_url=VALS_MEDCODE_SOURCE_URL,
        harness="Vals AI MedCode leaderboard",
        extractor=extract_vals_ai_results,
        max_response_bytes=VALS_AI_MAX_RESPONSE_BYTES,
        timeout_seconds=VALS_AI_TIMEOUT_SECONDS,
        enabled=True,
    ),
    VALS_MEDSCRIBE_EVAL_ID: PublicBenchmarkEvalConfig(
        id=VALS_MEDSCRIBE_EVAL_ID,
        name="MedScribe",
        description="MedScribe scores.",
        min_score=0,
        max_score=100,
        source_name="Vals AI",
        source_url=VALS_MEDSCRIBE_SOURCE_URL,
        harness="Vals AI MedScribe leaderboard",
        extractor=extract_vals_ai_results,
        max_response_bytes=VALS_AI_MAX_RESPONSE_BYTES,
        timeout_seconds=VALS_AI_TIMEOUT_SECONDS,
        enabled=True,
    ),
    VALS_MMLU_PRO_EVAL_ID: PublicBenchmarkEvalConfig(
        id=VALS_MMLU_PRO_EVAL_ID,
        name="MMLU Pro",
        description="MMLU Pro scores.",
        min_score=0,
        max_score=100,
        source_name="Vals AI",
        source_url=VALS_MMLU_PRO_SOURCE_URL,
        harness="Vals AI MMLU Pro leaderboard",
        extractor=extract_vals_ai_results,
        max_response_bytes=VALS_AI_MAX_RESPONSE_BYTES,
        timeout_seconds=VALS_AI_TIMEOUT_SECONDS,
        enabled=True,
    ),
    VALS_MMMU_PRO_EVAL_ID: PublicBenchmarkEvalConfig(
        id=VALS_MMMU_PRO_EVAL_ID,
        name="MMMU Pro",
        description="MMMU Pro scores.",
        min_score=0,
        max_score=100,
        source_name="Vals AI",
        source_url=VALS_MMMU_PRO_SOURCE_URL,
        harness="Vals AI MMMU Pro leaderboard",
        extractor=extract_vals_ai_results,
        max_response_bytes=VALS_AI_MAX_RESPONSE_BYTES,
        timeout_seconds=VALS_AI_TIMEOUT_SECONDS,
        enabled=True,
    ),
    VALS_MORTGAGE_TAX_EVAL_ID: PublicBenchmarkEvalConfig(
        id=VALS_MORTGAGE_TAX_EVAL_ID,
        name="MortgageTax",
        description="MortgageTax scores.",
        min_score=0,
        max_score=100,
        source_name="Vals AI",
        source_url=VALS_MORTGAGE_TAX_SOURCE_URL,
        harness="Vals AI MortgageTax leaderboard",
        extractor=extract_vals_ai_results,
        max_response_bytes=VALS_AI_MAX_RESPONSE_BYTES,
        timeout_seconds=VALS_AI_TIMEOUT_SECONDS,
        enabled=True,
    ),
    VALS_SWE_BENCH_VERIFIED_EVAL_ID: PublicBenchmarkEvalConfig(
        id=VALS_SWE_BENCH_VERIFIED_EVAL_ID,
        name="SWE-bench Verified",
        description="SWE-bench Verified scores.",
        min_score=0,
        max_score=100,
        source_name="Vals AI",
        source_url=VALS_SWE_BENCH_VERIFIED_SOURCE_URL,
        harness="Vals AI SWE-bench Verified leaderboard",
        extractor=extract_vals_ai_results,
        max_response_bytes=VALS_AI_MAX_RESPONSE_BYTES,
        timeout_seconds=VALS_AI_TIMEOUT_SECONDS,
        enabled=True,
    ),
    VALS_TAX_EVAL_V2_EVAL_ID: PublicBenchmarkEvalConfig(
        id=VALS_TAX_EVAL_V2_EVAL_ID,
        name="TaxEval v2",
        description="TaxEval v2 scores.",
        min_score=0,
        max_score=100,
        source_name="Vals AI",
        source_url=VALS_TAX_EVAL_V2_SOURCE_URL,
        harness="Vals AI TaxEval v2 leaderboard",
        extractor=extract_vals_ai_results,
        max_response_bytes=VALS_AI_MAX_RESPONSE_BYTES,
        timeout_seconds=VALS_AI_TIMEOUT_SECONDS,
        enabled=True,
    ),
    VALS_TERMINAL_BENCH_2_1_EVAL_ID: PublicBenchmarkEvalConfig(
        id=VALS_TERMINAL_BENCH_2_1_EVAL_ID,
        name="Terminal-Bench 2.1",
        description="Terminal-Bench 2.1 scores.",
        min_score=0,
        max_score=100,
        source_name="Vals AI",
        source_url=VALS_TERMINAL_BENCH_2_1_SOURCE_URL,
        harness="Vals AI Terminal-Bench 2.1 leaderboard",
        extractor=extract_vals_ai_results,
        max_response_bytes=VALS_AI_MAX_RESPONSE_BYTES,
        timeout_seconds=VALS_AI_TIMEOUT_SECONDS,
        enabled=True,
    ),
    VALS_VIBE_CODE_BENCH_EVAL_ID: PublicBenchmarkEvalConfig(
        id=VALS_VIBE_CODE_BENCH_EVAL_ID,
        name="Vibe Code Bench v1.1",
        description="Vibe Code Bench v1.1 scores.",
        min_score=0,
        max_score=100,
        source_name="Vals AI",
        source_url=VALS_VIBE_CODE_BENCH_SOURCE_URL,
        harness="Vals AI Vibe Code Bench v1.1 leaderboard",
        extractor=extract_vals_ai_results,
        max_response_bytes=VALS_AI_MAX_RESPONSE_BYTES,
        timeout_seconds=VALS_AI_TIMEOUT_SECONDS,
        enabled=True,
    ),
}
