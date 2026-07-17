"""Registry for supported public benchmark evals."""

from __future__ import annotations

from agent_host.application.public_benchmark_evals.types import (
    PublicBenchmarkEvalConfig,
)

from .artificial_analysis.extractor import (
    extract_apex_agents_results,
    extract_critpt_results,
    extract_gdpval_results,
    extract_hle_results,
    extract_ifbench_results,
    extract_intelligence_index_results,
    extract_itbench_results,
    extract_long_context_reasoning_results,
    extract_omniscience_results,
    extract_scicode_results,
    extract_tau2_telecom_results,
    extract_terminalbench_hard_results,
)
from .scale_ai.extractor import extract_scale_leaderboard_results
from .vals_ai.extractor import extract_vals_ai_results

SCALE_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
SCALE_TIMEOUT_SECONDS = 10.0
ARTIFICIAL_ANALYSIS_MAX_RESPONSE_BYTES = 12 * 1024 * 1024
ARTIFICIAL_ANALYSIS_TIMEOUT_SECONDS = 10.0
VALS_AI_MAX_RESPONSE_BYTES = 6 * 1024 * 1024
VALS_AI_TIMEOUT_SECONDS = 10.0

AA_APEX_AGENTS_EVAL_ID = "evl_public_aa_apex_agents"
AA_APEX_AGENTS_SOURCE_URL = "https://artificialanalysis.ai/evaluations/apex-agents-aa"
AA_CRITPT_EVAL_ID = "evl_public_aa_critpt"
AA_CRITPT_SOURCE_URL = "https://artificialanalysis.ai/evaluations/critpt"
AA_GDPVAL_EVAL_ID = "evl_public_aa_gdpval"
AA_GDPVAL_SOURCE_URL = "https://artificialanalysis.ai/evaluations/gdpval-aa"
AA_HLE_EVAL_ID = "evl_public_aa_hle"
AA_HLE_SOURCE_URL = "https://artificialanalysis.ai/evaluations/humanitys-last-exam"
AA_IFBENCH_EVAL_ID = "evl_public_aa_ifbench"
AA_IFBENCH_SOURCE_URL = "https://artificialanalysis.ai/evaluations/ifbench"
AA_INTELLIGENCE_INDEX_EVAL_ID = "evl_public_aa_intelligence_index"
AA_INTELLIGENCE_INDEX_SOURCE_URL = (
    "https://artificialanalysis.ai/evaluations/artificial-analysis-intelligence-index"
)
AA_ITBENCH_EVAL_ID = "evl_public_aa_itbench"
AA_ITBENCH_SOURCE_URL = "https://artificialanalysis.ai/evaluations/itbench-aa"
AA_LONG_CONTEXT_REASONING_EVAL_ID = "evl_public_aa_long_context_reasoning"
AA_LONG_CONTEXT_REASONING_SOURCE_URL = "https://artificialanalysis.ai/evaluations/artificial-analysis-long-context-reasoning"
AA_OMNISCIENCE_EVAL_ID = "evl_public_aa_omniscience"
AA_OMNISCIENCE_SOURCE_URL = "https://artificialanalysis.ai/evaluations/omniscience"
AA_SCICODE_EVAL_ID = "evl_public_aa_scicode"
AA_SCICODE_SOURCE_URL = "https://artificialanalysis.ai/evaluations/scicode"
AA_TAU2_TELECOM_EVAL_ID = "evl_public_aa_tau2_telecom"
AA_TAU2_TELECOM_SOURCE_URL = "https://artificialanalysis.ai/evaluations/tau2-bench"
AA_TERMINALBENCH_HARD_EVAL_ID = "evl_public_aa_terminalbench_hard"
AA_TERMINALBENCH_HARD_SOURCE_URL = (
    "https://artificialanalysis.ai/evaluations/terminalbench-hard"
)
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
    AA_APEX_AGENTS_EVAL_ID: PublicBenchmarkEvalConfig(
        id=AA_APEX_AGENTS_EVAL_ID,
        name="APEX-Agents-AA",
        description=(
            "Long-horizon agent tasks across professional services workflows "
            "with files, workplace tools, and rubric-graded outcomes."
        ),
        min_score=0,
        max_score=100,
        source_id="artificial_analysis",
        source_name="Artificial Analysis",
        source_url=AA_APEX_AGENTS_SOURCE_URL,
        harness="Artificial Analysis APEX-Agents-AA leaderboard",
        extractor=extract_apex_agents_results,
        max_response_bytes=ARTIFICIAL_ANALYSIS_MAX_RESPONSE_BYTES,
        timeout_seconds=ARTIFICIAL_ANALYSIS_TIMEOUT_SECONDS,
        enabled=True,
    ),
    AA_CRITPT_EVAL_ID: PublicBenchmarkEvalConfig(
        id=AA_CRITPT_EVAL_ID,
        name="CritPt",
        description=(
            "Research-level physics reasoning problems across multiple subfields "
            "with guess-resistant numeric, symbolic, and code answers."
        ),
        min_score=0,
        max_score=100,
        source_id="artificial_analysis",
        source_name="Artificial Analysis",
        source_url=AA_CRITPT_SOURCE_URL,
        harness="Artificial Analysis CritPt leaderboard",
        extractor=extract_critpt_results,
        max_response_bytes=ARTIFICIAL_ANALYSIS_MAX_RESPONSE_BYTES,
        timeout_seconds=ARTIFICIAL_ANALYSIS_TIMEOUT_SECONDS,
        enabled=True,
    ),
    AA_GDPVAL_EVAL_ID: PublicBenchmarkEvalConfig(
        id=AA_GDPVAL_EVAL_ID,
        name="GDPval-AA",
        description=(
            "Real-world professional tasks across occupations and industries, "
            "including documents, slides, diagrams, and spreadsheets."
        ),
        min_score=0,
        max_score=2500,
        source_id="artificial_analysis",
        source_name="Artificial Analysis",
        source_url=AA_GDPVAL_SOURCE_URL,
        harness="Artificial Analysis GDPval-AA leaderboard",
        extractor=extract_gdpval_results,
        max_response_bytes=ARTIFICIAL_ANALYSIS_MAX_RESPONSE_BYTES,
        timeout_seconds=ARTIFICIAL_ANALYSIS_TIMEOUT_SECONDS,
        enabled=True,
    ),
    AA_HLE_EVAL_ID: PublicBenchmarkEvalConfig(
        id=AA_HLE_EVAL_ID,
        name="Humanity's Last Exam",
        description=(
            "Frontier academic questions across math, science, and humanities "
            "that require expert understanding rather than lookup."
        ),
        min_score=0,
        max_score=100,
        source_id="artificial_analysis",
        source_name="Artificial Analysis",
        source_url=AA_HLE_SOURCE_URL,
        harness="Artificial Analysis Humanity's Last Exam leaderboard",
        extractor=extract_hle_results,
        max_response_bytes=ARTIFICIAL_ANALYSIS_MAX_RESPONSE_BYTES,
        timeout_seconds=ARTIFICIAL_ANALYSIS_TIMEOUT_SECONDS,
        enabled=True,
    ),
    AA_IFBENCH_EVAL_ID: PublicBenchmarkEvalConfig(
        id=AA_IFBENCH_EVAL_ID,
        name="IFBench",
        description=(
            "Precise instruction-following on diverse, verifiable output "
            "constraints, especially unseen constraint types."
        ),
        min_score=0,
        max_score=100,
        source_id="artificial_analysis",
        source_name="Artificial Analysis",
        source_url=AA_IFBENCH_SOURCE_URL,
        harness="Artificial Analysis IFBench leaderboard",
        extractor=extract_ifbench_results,
        max_response_bytes=ARTIFICIAL_ANALYSIS_MAX_RESPONSE_BYTES,
        timeout_seconds=ARTIFICIAL_ANALYSIS_TIMEOUT_SECONDS,
        enabled=True,
    ),
    AA_INTELLIGENCE_INDEX_EVAL_ID: PublicBenchmarkEvalConfig(
        id=AA_INTELLIGENCE_INDEX_EVAL_ID,
        name="Artificial Analysis Intelligence Index",
        description=(
            "Composite score across math, science, coding, long-context, "
            "instruction-following, tool-use, and factual-reliability evals."
        ),
        min_score=0,
        max_score=100,
        source_id="artificial_analysis",
        source_name="Artificial Analysis",
        source_url=AA_INTELLIGENCE_INDEX_SOURCE_URL,
        harness="Artificial Analysis Intelligence Index leaderboard",
        extractor=extract_intelligence_index_results,
        max_response_bytes=ARTIFICIAL_ANALYSIS_MAX_RESPONSE_BYTES,
        timeout_seconds=ARTIFICIAL_ANALYSIS_TIMEOUT_SECONDS,
        enabled=True,
    ),
    AA_ITBENCH_EVAL_ID: PublicBenchmarkEvalConfig(
        id=AA_ITBENCH_EVAL_ID,
        name="ITBench-AA",
        description=(
            "Kubernetes incident root-cause analysis from alerts, traces, "
            "metrics, and topology snapshots."
        ),
        min_score=0,
        max_score=100,
        source_id="artificial_analysis",
        source_name="Artificial Analysis",
        source_url=AA_ITBENCH_SOURCE_URL,
        harness="Artificial Analysis ITBench-AA leaderboard",
        extractor=extract_itbench_results,
        max_response_bytes=ARTIFICIAL_ANALYSIS_MAX_RESPONSE_BYTES,
        timeout_seconds=ARTIFICIAL_ANALYSIS_TIMEOUT_SECONDS,
        enabled=True,
    ),
    AA_LONG_CONTEXT_REASONING_EVAL_ID: PublicBenchmarkEvalConfig(
        id=AA_LONG_CONTEXT_REASONING_EVAL_ID,
        name="AA Long Context Reasoning",
        description=(
            "Long-document reasoning over 10k-100k token materials, requiring "
            "synthesis across dispersed sections."
        ),
        min_score=0,
        max_score=100,
        source_id="artificial_analysis",
        source_name="Artificial Analysis",
        source_url=AA_LONG_CONTEXT_REASONING_SOURCE_URL,
        harness="Artificial Analysis Long Context Reasoning leaderboard",
        extractor=extract_long_context_reasoning_results,
        max_response_bytes=ARTIFICIAL_ANALYSIS_MAX_RESPONSE_BYTES,
        timeout_seconds=ARTIFICIAL_ANALYSIS_TIMEOUT_SECONDS,
        enabled=True,
    ),
    AA_OMNISCIENCE_EVAL_ID: PublicBenchmarkEvalConfig(
        id=AA_OMNISCIENCE_EVAL_ID,
        name="AA-Omniscience",
        description=(
            "Cross-domain factual recall and calibration, rewarding correct "
            "answers while penalizing hallucinated guesses."
        ),
        min_score=-100,
        max_score=100,
        source_id="artificial_analysis",
        source_name="Artificial Analysis",
        source_url=AA_OMNISCIENCE_SOURCE_URL,
        harness="Artificial Analysis AA-Omniscience leaderboard",
        extractor=extract_omniscience_results,
        max_response_bytes=ARTIFICIAL_ANALYSIS_MAX_RESPONSE_BYTES,
        timeout_seconds=ARTIFICIAL_ANALYSIS_TIMEOUT_SECONDS,
        enabled=True,
    ),
    AA_SCICODE_EVAL_ID: PublicBenchmarkEvalConfig(
        id=AA_SCICODE_EVAL_ID,
        name="SciCode",
        description=(
            "Scientific research coding tasks that combine domain knowledge, "
            "reasoning, and code synthesis across natural science fields."
        ),
        min_score=0,
        max_score=100,
        source_id="artificial_analysis",
        source_name="Artificial Analysis",
        source_url=AA_SCICODE_SOURCE_URL,
        harness="Artificial Analysis SciCode leaderboard",
        extractor=extract_scicode_results,
        max_response_bytes=ARTIFICIAL_ANALYSIS_MAX_RESPONSE_BYTES,
        timeout_seconds=ARTIFICIAL_ANALYSIS_TIMEOUT_SECONDS,
        enabled=True,
    ),
    AA_TAU2_TELECOM_EVAL_ID: PublicBenchmarkEvalConfig(
        id=AA_TAU2_TELECOM_EVAL_ID,
        name="tau2-Bench Telecom",
        description=(
            "Conversational telecom support tasks where agent and user coordinate "
            "tool actions to resolve service issues."
        ),
        min_score=0,
        max_score=100,
        source_id="artificial_analysis",
        source_name="Artificial Analysis",
        source_url=AA_TAU2_TELECOM_SOURCE_URL,
        harness="Artificial Analysis tau2-Bench Telecom leaderboard",
        extractor=extract_tau2_telecom_results,
        max_response_bytes=ARTIFICIAL_ANALYSIS_MAX_RESPONSE_BYTES,
        timeout_seconds=ARTIFICIAL_ANALYSIS_TIMEOUT_SECONDS,
        enabled=True,
    ),
    AA_TERMINALBENCH_HARD_EVAL_ID: PublicBenchmarkEvalConfig(
        id=AA_TERMINALBENCH_HARD_EVAL_ID,
        name="Terminal-Bench Hard",
        description=(
            "Hard terminal-environment agent tasks across software engineering, "
            "system administration, debugging, and data processing."
        ),
        min_score=0,
        max_score=100,
        source_id="artificial_analysis",
        source_name="Artificial Analysis",
        source_url=AA_TERMINALBENCH_HARD_SOURCE_URL,
        harness="Artificial Analysis Terminal-Bench Hard leaderboard",
        extractor=extract_terminalbench_hard_results,
        max_response_bytes=ARTIFICIAL_ANALYSIS_MAX_RESPONSE_BYTES,
        timeout_seconds=ARTIFICIAL_ANALYSIS_TIMEOUT_SECONDS,
        enabled=True,
    ),
    HIL_EVAL_ID: PublicBenchmarkEvalConfig(
        id=HIL_EVAL_ID,
        name="HiL-Bench",
        description=(
            "Help-seeking judgment for agents, testing when to ask targeted "
            "clarifying questions instead of guessing past missing context."
        ),
        min_score=0,
        max_score=100,
        source_id="scale_ai",
        source_name="Scale AI",
        source_url=HIL_SOURCE_URL,
        harness="Scale HiL-Bench leaderboard",
        extractor=extract_scale_leaderboard_results,
        max_response_bytes=SCALE_MAX_RESPONSE_BYTES,
        timeout_seconds=SCALE_TIMEOUT_SECONDS,
        enabled=True,
    ),
    MCP_ATLAS_EVAL_ID: PublicBenchmarkEvalConfig(
        id=MCP_ATLAS_EVAL_ID,
        name="MCP Atlas",
        description=(
            "Real-world tool-use workflows using MCP servers, testing tool "
            "discovery, parameter selection, error recovery, and synthesis."
        ),
        min_score=0,
        max_score=100,
        source_id="scale_ai",
        source_name="Scale AI",
        source_url=MCP_ATLAS_SOURCE_URL,
        harness="Scale MCP Atlas leaderboard",
        extractor=extract_scale_leaderboard_results,
        max_response_bytes=SCALE_MAX_RESPONSE_BYTES,
        timeout_seconds=SCALE_TIMEOUT_SECONDS,
        enabled=True,
    ),
    SWE_BENCH_PRO_PRIVATE_EVAL_ID: PublicBenchmarkEvalConfig(
        id=SWE_BENCH_PRO_PRIVATE_EVAL_ID,
        name="SWE-Bench Pro Private",
        description=(
            "Held-out long-horizon software engineering tasks in realistic "
            "repositories, with ambiguous issues and reproducible tests."
        ),
        min_score=0,
        max_score=100,
        source_id="scale_ai",
        source_name="Scale AI",
        source_url=SWE_BENCH_PRO_PRIVATE_SOURCE_URL,
        harness="Scale SWE-Bench Pro private leaderboard",
        extractor=extract_scale_leaderboard_results,
        max_response_bytes=SCALE_MAX_RESPONSE_BYTES,
        timeout_seconds=SCALE_TIMEOUT_SECONDS,
        enabled=True,
        allow_empty_scores=True,
    ),
    SWE_BENCH_PRO_PUBLIC_EVAL_ID: PublicBenchmarkEvalConfig(
        id=SWE_BENCH_PRO_PUBLIC_EVAL_ID,
        name="SWE-Bench Pro Public",
        description=(
            "Public long-horizon software engineering tasks in realistic "
            "repositories, with ambiguous issues and reproducible tests."
        ),
        min_score=0,
        max_score=100,
        source_id="scale_ai",
        source_name="Scale AI",
        source_url=SWE_BENCH_PRO_PUBLIC_SOURCE_URL,
        harness="Scale SWE-Bench Pro public leaderboard",
        extractor=extract_scale_leaderboard_results,
        max_response_bytes=SCALE_MAX_RESPONSE_BYTES,
        timeout_seconds=SCALE_TIMEOUT_SECONDS,
        enabled=True,
        allow_empty_scores=True,
    ),
    SWE_ATLAS_QNA_EVAL_ID: PublicBenchmarkEvalConfig(
        id=SWE_ATLAS_QNA_EVAL_ID,
        name="SWE Atlas - Codebase QnA",
        description=(
            "Deep codebase comprehension questions requiring runtime analysis, "
            "multi-file reasoning, and synthesized technical answers."
        ),
        min_score=0,
        max_score=100,
        source_id="scale_ai",
        source_name="Scale AI",
        source_url=SWE_ATLAS_QNA_SOURCE_URL,
        harness="Scale SWE Atlas Codebase QnA leaderboard",
        extractor=extract_scale_leaderboard_results,
        max_response_bytes=SCALE_MAX_RESPONSE_BYTES,
        timeout_seconds=SCALE_TIMEOUT_SECONDS,
        enabled=True,
    ),
    SWE_ATLAS_REFACTORING_EVAL_ID: PublicBenchmarkEvalConfig(
        id=SWE_ATLAS_REFACTORING_EVAL_ID,
        name="SWE Atlas - Refactoring",
        description=(
            "Large-scope code refactoring tasks that improve structure while "
            "preserving behavior, tests, and maintainability."
        ),
        min_score=0,
        max_score=100,
        source_id="scale_ai",
        source_name="Scale AI",
        source_url=SWE_ATLAS_REFACTORING_SOURCE_URL,
        harness="Scale SWE Atlas Refactoring leaderboard",
        extractor=extract_scale_leaderboard_results,
        max_response_bytes=SCALE_MAX_RESPONSE_BYTES,
        timeout_seconds=SCALE_TIMEOUT_SECONDS,
        enabled=True,
    ),
    SWE_ATLAS_TW_EVAL_ID: PublicBenchmarkEvalConfig(
        id=SWE_ATLAS_TW_EVAL_ID,
        name="SWE Atlas - Test Writing",
        description=(
            "Production test-writing tasks requiring codebase exploration, "
            "targeted coverage, and convention-following test code."
        ),
        min_score=0,
        max_score=100,
        source_id="scale_ai",
        source_name="Scale AI",
        source_url=SWE_ATLAS_TW_SOURCE_URL,
        harness="Scale SWE Atlas Test Writing leaderboard",
        extractor=extract_scale_leaderboard_results,
        max_response_bytes=SCALE_MAX_RESPONSE_BYTES,
        timeout_seconds=SCALE_TIMEOUT_SECONDS,
        enabled=True,
    ),
    VALS_CORP_FIN_V2_EVAL_ID: PublicBenchmarkEvalConfig(
        id=VALS_CORP_FIN_V2_EVAL_ID,
        name="CorpFin v2",
        description=(
            "Long-context finance and legal questions over credit agreements, "
            "including large-context retrieval and document understanding."
        ),
        min_score=0,
        max_score=100,
        source_id="vals_ai",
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
        description=(
            "Financial analyst tasks over public company filings, testing "
            "retrieval, precise numerical work, and industry conventions."
        ),
        min_score=0,
        max_score=100,
        source_id="vals_ai",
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
        description=(
            "Graduate-level STEM questions designed to require deep reasoning "
            "rather than fact recall or search."
        ),
        min_score=0,
        max_score=100,
        source_id="vals_ai",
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
        description=(
            "Legal reasoning tasks covering issue spotting, rule recall, "
            "rule application, interpretation, and rhetorical understanding."
        ),
        min_score=0,
        max_score=100,
        source_id="vals_ai",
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
        description=(
            "Competitive programming code-generation tasks from recent contest "
            "platforms, scored against hidden functional tests."
        ),
        min_score=0,
        max_score=100,
        source_id="vals_ai",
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
        description=(
            "Medical billing coding from realistic patient records, testing "
            "ICD-10-CM diagnosis coding across full hospital stays."
        ),
        min_score=0,
        max_score=100,
        source_id="vals_ai",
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
        description=(
            "Clinical documentation tasks that generate SOAP notes from visit "
            "transcripts while preserving accuracy and compliance."
        ),
        min_score=0,
        max_score=100,
        source_id="vals_ai",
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
        description=(
            "Academic multiple-choice questions across STEM, humanities, and "
            "social sciences, with expanded choices and expert-verified items."
        ),
        min_score=0,
        max_score=100,
        source_id="vals_ai",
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
        description=(
            "Multimodal graduate-level questions across many disciplines, "
            "requiring reasoning over interleaved text and images."
        ),
        min_score=0,
        max_score=100,
        source_id="vals_ai",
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
        description=(
            "Multimodal extraction from mortgage tax certificate images, "
            "including semantic fields and numerical amount calculations."
        ),
        min_score=0,
        max_score=100,
        source_id="vals_ai",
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
        description=(
            "Production software issue-resolution tasks where agents patch "
            "real repositories and pass validation tests."
        ),
        min_score=0,
        max_score=100,
        source_id="vals_ai",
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
        description=(
            "Hard tax question answering with both answer correctness and "
            "structured reasoning over tax rules and calculations."
        ),
        min_score=0,
        max_score=100,
        source_id="vals_ai",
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
        description=(
            "Sandboxed terminal tasks across model training, system "
            "administration, software engineering, and command execution."
        ),
        min_score=0,
        max_score=100,
        source_id="vals_ai",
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
        description=(
            "End-to-end web app building from natural-language product specs, "
            "scored with functional point-and-click tests."
        ),
        min_score=0,
        max_score=100,
        source_id="vals_ai",
        source_name="Vals AI",
        source_url=VALS_VIBE_CODE_BENCH_SOURCE_URL,
        harness="Vals AI Vibe Code Bench v1.1 leaderboard",
        extractor=extract_vals_ai_results,
        max_response_bytes=VALS_AI_MAX_RESPONSE_BYTES,
        timeout_seconds=VALS_AI_TIMEOUT_SECONDS,
        enabled=True,
    ),
}
