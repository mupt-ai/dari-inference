"""Registry for supported public benchmark evals."""

from __future__ import annotations

from functools import partial

from agent_host.application.public_benchmark_evals.types import (
    AliasMapping,
    PublicBenchmarkExtraction,
    PublicBenchmarkEvalConfig,
    PublicBenchmarkFetchRequest,
)

from .artificial_analysis.extractor import (
    ArtificialAnalysisBenchmarkSpec,
    extract_artificial_analysis_results,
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
from .designarena.extractor import extract_designarena_results
from .scale_ai.extractor import extract_scale_leaderboard_results
from .vals_ai.extractor import extract_vals_ai_results

SCALE_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
SCALE_TIMEOUT_SECONDS = 10.0
ARTIFICIAL_ANALYSIS_MAX_RESPONSE_BYTES = 12 * 1024 * 1024
ARTIFICIAL_ANALYSIS_TIMEOUT_SECONDS = 10.0
VALS_AI_MAX_RESPONSE_BYTES = 6 * 1024 * 1024
VALS_AI_TIMEOUT_SECONDS = 10.0
DESIGNARENA_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
DESIGNARENA_TIMEOUT_SECONDS = 15.0
DESIGNARENA_LEADERBOARD_API_URL = "https://www.designarena.ai/api/leaderboard"
DESIGNARENA_UI_COMPONENTS_EVAL_ID = "evl_public_designarena_ui_components"
DESIGNARENA_UI_COMPONENTS_SOURCE_URL = (
    "https://www.designarena.ai/leaderboard/ui-components"
)
DESIGNARENA_WEBSITE_EVAL_ID = "evl_public_designarena_website"
DESIGNARENA_WEBSITE_SOURCE_URL = "https://www.designarena.ai/leaderboard/website"
DESIGNARENA_DATA_VIZ_EVAL_ID = "evl_public_designarena_data_viz"
DESIGNARENA_DATA_VIZ_SOURCE_URL = "https://www.designarena.ai/leaderboard/data-viz"
DESIGNARENA_GAME_DEV_EVAL_ID = "evl_public_designarena_game_dev"
DESIGNARENA_GAME_DEV_SOURCE_URL = "https://www.designarena.ai/leaderboard/game-dev"
DESIGNARENA_3D_DESIGN_EVAL_ID = "evl_public_designarena_3d_design"
DESIGNARENA_3D_DESIGN_SOURCE_URL = "https://www.designarena.ai/leaderboard/3d-design"
DESIGNARENA_SVG_EVAL_ID = "evl_public_designarena_svg"
DESIGNARENA_SVG_SOURCE_URL = "https://www.designarena.ai/leaderboard/svgs"
DESIGNARENA_ASCII_EVAL_ID = "evl_public_designarena_ascii"
DESIGNARENA_ASCII_SOURCE_URL = "https://www.designarena.ai/leaderboard/ascii"
DESIGNARENA_CODE_OVERALL_EVAL_ID = "evl_public_designarena_code_overall"
DESIGNARENA_CODE_OVERALL_SOURCE_URL = "https://www.designarena.ai/leaderboard/code"


def _designarena_fetch_request(
    *, category: str, source_url: str
) -> PublicBenchmarkFetchRequest:
    return PublicBenchmarkFetchRequest(
        method="POST",
        body=f'{{"arenaType":"models","category":"{category}"}}',
        headers={
            "content-type": "application/json",
            "referer": source_url,
            "user-agent": "dari-public-benchmark-sync/1.0",
        },
        url=DESIGNARENA_LEADERBOARD_API_URL,
    )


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
    DESIGNARENA_UI_COMPONENTS_EVAL_ID: PublicBenchmarkEvalConfig(
        id=DESIGNARENA_UI_COMPONENTS_EVAL_ID,
        name="DesignArena UI Components",
        description=(
            "Crowdsourced head-to-head arena for generated UI components, "
            "ranked by Bradley-Terry Elo from pairwise votes."
        ),
        min_score=0,
        max_score=3000,
        source_id="designarena",
        source_name="DesignArena",
        source_url=DESIGNARENA_UI_COMPONENTS_SOURCE_URL,
        harness="DesignArena UI Components leaderboard",
        extractor=extract_designarena_results,
        max_response_bytes=DESIGNARENA_MAX_RESPONSE_BYTES,
        timeout_seconds=DESIGNARENA_TIMEOUT_SECONDS,
        enabled=True,
        fetch_request=_designarena_fetch_request(
            category="uicomponent", source_url=DESIGNARENA_UI_COMPONENTS_SOURCE_URL
        ),
    ),
    DESIGNARENA_WEBSITE_EVAL_ID: PublicBenchmarkEvalConfig(
        id=DESIGNARENA_WEBSITE_EVAL_ID,
        name="DesignArena Website",
        description=(
            "Crowdsourced head-to-head arena for generated websites, ranked "
            "by Bradley-Terry Elo from pairwise votes on full-page designs."
        ),
        min_score=0,
        max_score=3000,
        source_id="designarena",
        source_name="DesignArena",
        source_url=DESIGNARENA_WEBSITE_SOURCE_URL,
        harness="DesignArena Website leaderboard",
        extractor=extract_designarena_results,
        max_response_bytes=DESIGNARENA_MAX_RESPONSE_BYTES,
        timeout_seconds=DESIGNARENA_TIMEOUT_SECONDS,
        enabled=True,
        fetch_request=_designarena_fetch_request(
            category="website", source_url=DESIGNARENA_WEBSITE_SOURCE_URL
        ),
    ),
    DESIGNARENA_DATA_VIZ_EVAL_ID: PublicBenchmarkEvalConfig(
        id=DESIGNARENA_DATA_VIZ_EVAL_ID,
        name="DesignArena Data Visualization",
        description=(
            "Crowdsourced head-to-head arena for generated data visualizations "
            "and charts, ranked by Bradley-Terry Elo from pairwise votes."
        ),
        min_score=0,
        max_score=3000,
        source_id="designarena",
        source_name="DesignArena",
        source_url=DESIGNARENA_DATA_VIZ_SOURCE_URL,
        harness="DesignArena Data Visualization leaderboard",
        extractor=extract_designarena_results,
        max_response_bytes=DESIGNARENA_MAX_RESPONSE_BYTES,
        timeout_seconds=DESIGNARENA_TIMEOUT_SECONDS,
        enabled=True,
        fetch_request=_designarena_fetch_request(
            category="dataviz", source_url=DESIGNARENA_DATA_VIZ_SOURCE_URL
        ),
    ),
    DESIGNARENA_GAME_DEV_EVAL_ID: PublicBenchmarkEvalConfig(
        id=DESIGNARENA_GAME_DEV_EVAL_ID,
        name="DesignArena Game Dev",
        description=(
            "Crowdsourced head-to-head arena for generated browser games, "
            "ranked by Bradley-Terry Elo from pairwise votes on playable output."
        ),
        min_score=0,
        max_score=3000,
        source_id="designarena",
        source_name="DesignArena",
        source_url=DESIGNARENA_GAME_DEV_SOURCE_URL,
        harness="DesignArena Game Dev leaderboard",
        extractor=extract_designarena_results,
        max_response_bytes=DESIGNARENA_MAX_RESPONSE_BYTES,
        timeout_seconds=DESIGNARENA_TIMEOUT_SECONDS,
        enabled=True,
        fetch_request=_designarena_fetch_request(
            category="gamedev", source_url=DESIGNARENA_GAME_DEV_SOURCE_URL
        ),
    ),
    DESIGNARENA_3D_DESIGN_EVAL_ID: PublicBenchmarkEvalConfig(
        id=DESIGNARENA_3D_DESIGN_EVAL_ID,
        name="DesignArena 3D Design",
        description=(
            "Crowdsourced head-to-head arena for generated 3D models and "
            "environments, ranked by Bradley-Terry Elo from pairwise votes."
        ),
        min_score=0,
        max_score=3000,
        source_id="designarena",
        source_name="DesignArena",
        source_url=DESIGNARENA_3D_DESIGN_SOURCE_URL,
        harness="DesignArena 3D Design leaderboard",
        extractor=extract_designarena_results,
        max_response_bytes=DESIGNARENA_MAX_RESPONSE_BYTES,
        timeout_seconds=DESIGNARENA_TIMEOUT_SECONDS,
        enabled=True,
        fetch_request=_designarena_fetch_request(
            category="3d", source_url=DESIGNARENA_3D_DESIGN_SOURCE_URL
        ),
    ),
    DESIGNARENA_SVG_EVAL_ID: PublicBenchmarkEvalConfig(
        id=DESIGNARENA_SVG_EVAL_ID,
        name="DesignArena SVG",
        description=(
            "Crowdsourced head-to-head arena for generated SVG artwork and "
            "vector graphics, ranked by Bradley-Terry Elo from pairwise votes."
        ),
        min_score=0,
        max_score=3000,
        source_id="designarena",
        source_name="DesignArena",
        source_url=DESIGNARENA_SVG_SOURCE_URL,
        harness="DesignArena SVG leaderboard",
        extractor=extract_designarena_results,
        max_response_bytes=DESIGNARENA_MAX_RESPONSE_BYTES,
        timeout_seconds=DESIGNARENA_TIMEOUT_SECONDS,
        enabled=True,
        fetch_request=_designarena_fetch_request(
            category="svg", source_url=DESIGNARENA_SVG_SOURCE_URL
        ),
    ),
    DESIGNARENA_ASCII_EVAL_ID: PublicBenchmarkEvalConfig(
        id=DESIGNARENA_ASCII_EVAL_ID,
        name="DesignArena ASCII Art",
        description=(
            "Crowdsourced head-to-head arena for generated ASCII art, ranked "
            "by Bradley-Terry Elo from pairwise votes on text-based designs."
        ),
        min_score=0,
        max_score=3000,
        source_id="designarena",
        source_name="DesignArena",
        source_url=DESIGNARENA_ASCII_SOURCE_URL,
        harness="DesignArena ASCII Art leaderboard",
        extractor=extract_designarena_results,
        max_response_bytes=DESIGNARENA_MAX_RESPONSE_BYTES,
        timeout_seconds=DESIGNARENA_TIMEOUT_SECONDS,
        enabled=True,
        fetch_request=_designarena_fetch_request(
            category="ascii", source_url=DESIGNARENA_ASCII_SOURCE_URL
        ),
    ),
    DESIGNARENA_CODE_OVERALL_EVAL_ID: PublicBenchmarkEvalConfig(
        id=DESIGNARENA_CODE_OVERALL_EVAL_ID,
        name="DesignArena Code Overall",
        description=(
            "Crowdsourced head-to-head arena across all frontend code "
            "generation categories (websites, UI components, games, data viz, "
            "3D, SVG, ASCII), ranked by Bradley-Terry Elo from pairwise votes."
        ),
        min_score=0,
        max_score=3000,
        source_id="designarena",
        source_name="DesignArena",
        source_url=DESIGNARENA_CODE_OVERALL_SOURCE_URL,
        harness="DesignArena Code Overall leaderboard",
        extractor=extract_designarena_results,
        max_response_bytes=DESIGNARENA_MAX_RESPONSE_BYTES,
        timeout_seconds=DESIGNARENA_TIMEOUT_SECONDS,
        enabled=True,
        fetch_request=_designarena_fetch_request(
            category="allcategories", source_url=DESIGNARENA_CODE_OVERALL_SOURCE_URL
        ),
    ),
}


def _extract_aa_published_score(
    spec: ArtificialAnalysisBenchmarkSpec,
    source_text: str,
    model_aliases: AliasMapping,
) -> PublicBenchmarkExtraction:
    return extract_artificial_analysis_results(source_text, spec, model_aliases)


for eval_id, name, slug, score_field, maximum in (
    (
        "evl_public_aa_analyst_agent",
        "AA-AnalystAgent",
        "aa-analyst-agent",
        "AA-AnalystAgent",
        100,
    ),
    ("evl_public_aa_briefcase", "AA-Briefcase", "aa-briefcase", "aaBriefcaseElo", 3000),
    (
        "evl_public_aa_automationbench",
        "AutomationBench-AA",
        "automationbench-aa",
        "automationBenchScore",
        100,
    ),
    (
        "evl_public_aa_enterprise_ops_gym",
        "EnterpriseOps-Gym-AA",
        "enterprise-ops-gym-aa",
        "EnterpriseOps-Gym-AA",
        100,
    ),
    ("evl_public_aa_gdp_pdf", "GDP.pdf", "gdp-pdf", "GDP.pdf", 100),
    ("evl_public_aa_gpqa_diamond", "GPQA Diamond", "gpqa-diamond", "GPQA Diamond", 100),
    (
        "evl_public_aa_harvey_lab",
        "Harvey LAB-AA",
        "harvey-lab-aa",
        "Harvey LAB-AA",
        100,
    ),
    ("evl_public_aa_mlcr", "MLCR-AA", "mlcr-aa", "MLCR-AA", 100),
    ("evl_public_aa_mmmu_pro", "MMMU-Pro", "mmmu-pro", "MMMU-Pro", 100),
    ("evl_public_aa_tau3_banking", "τ³-Banking", "tau3-banking", "𝜏³-Banking", 100),
    (
        "evl_public_aa_terminalbench_2_1",
        "Terminal-Bench v2.1",
        "terminalbench-v2-1",
        "Terminal-Bench v2.1",
        100,
    ),
    (
        "evl_public_aa_terminalbench_4_0",
        "Terminal-Bench v4.0",
        "terminalbench-v4-0",
        "Terminal-Bench v4.0",
        100,
    ),
):
    PUBLIC_BENCHMARK_EVALS[eval_id] = PublicBenchmarkEvalConfig(
        id=eval_id,
        name=name,
        description=f"Artificial Analysis {name}. Higher is better; "
        + (
            "published Elo midpoint."
            if maximum == 3000
            else "published score as a percentage."
        ),
        min_score=0,
        max_score=maximum,
        source_id="artificial_analysis",
        source_name="Artificial Analysis",
        source_url=f"https://artificialanalysis.ai/evaluations/{slug}",
        harness=f"Artificial Analysis {name} leaderboard",
        extractor=partial(
            _extract_aa_published_score,
            ArtificialAnalysisBenchmarkSpec(
                field=None,
                json_ld_field=score_field,
                multiplier=1 if maximum == 3000 else 100,
            ),
        ),
        max_response_bytes=ARTIFICIAL_ANALYSIS_MAX_RESPONSE_BYTES,
        timeout_seconds=ARTIFICIAL_ANALYSIS_TIMEOUT_SECONDS,
    )

for eval_id, name, slug in (
    ("evl_public_vals_biomysterybench", "BioMysteryBench", "biomysterybench"),
    ("evl_public_vals_code_migration", "Code Migration", "code-migration"),
    ("evl_public_vals_cyber", "CyberBench", "cyber"),
    ("evl_public_vals_excel_modeling", "Excel Modeling Benchmark", "emb"),
    ("evl_public_vals_hlab", "Harvey's Legal Agent Benchmark", "hlab"),
    ("evl_public_vals_ioi", "IOI", "ioi"),
    ("evl_public_vals_legal_research", "Legal Research", "legal_research"),
    ("evl_public_vals_programbench", "ProgramBench", "programbench"),
    ("evl_public_vals_proofbench", "ProofBench v1.1", "proof_bench"),
    (
        "evl_public_vals_public_benefits",
        "Public Benefits Bench",
        "public-benefits-bench",
    ),
    ("evl_public_vals_sage", "SAGE", "sage"),
    ("evl_public_vals_skillsbench", "SkillsBench", "skillsbench"),
    ("evl_public_vals_srebench", "SREBench", "srebench"),
    ("evl_public_vals_tax_agent", "Tax Agent Bench", "tax_agent_bench"),
    ("evl_public_vals_index", "Vals Index", "vals_index"),
    (
        "evl_public_vals_multimodal_index",
        "Vals Multimodal Index",
        "vals_multimodal_index",
    ),
    ("evl_public_vals_web_search", "Web Search", "web_search"),
):
    PUBLIC_BENCHMARK_EVALS[eval_id] = PublicBenchmarkEvalConfig(
        id=eval_id,
        name=name,
        description=f"Vals AI {name}: published overall accuracy field on a 0–100 scale; higher is better.",
        min_score=0,
        max_score=100,
        source_id="vals_ai",
        source_name="Vals AI",
        source_url=f"https://www.vals.ai/benchmarks/{slug}",
        harness=f"Vals AI {name} leaderboard",
        extractor=extract_vals_ai_results,
        max_response_bytes=VALS_AI_MAX_RESPONSE_BYTES,
        timeout_seconds=VALS_AI_TIMEOUT_SECONDS,
    )

for eval_id, name, slug in (
    ("evl_public_scale_drugdiscoverybench", "DrugDiscoveryBench", "drugdiscoverybench"),
    ("evl_public_scale_enigma", "EnigmaEval", "enigma_eval"),
    ("evl_public_scale_prbench_finance", "PRBench Finance", "prbench-finance"),
    ("evl_public_scale_prbench_legal", "PRBench Legal", "prbench-legal"),
    ("evl_public_scale_hle", "Humanity's Last Exam (Scale)", "humanitys_last_exam"),
    (
        "evl_public_scale_hle_text",
        "Humanity's Last Exam Text Only (Scale)",
        "humanitys_last_exam_text_only",
    ),
):
    PUBLIC_BENCHMARK_EVALS[eval_id] = PublicBenchmarkEvalConfig(
        id=eval_id,
        name=name,
        description=f"Scale {name}: published score as a percentage; higher is better.",
        min_score=0,
        max_score=100,
        source_id="scale_ai",
        source_name="Scale AI",
        source_url=f"https://labs.scale.com/leaderboard/{slug}",
        harness=f"Scale {name} leaderboard",
        extractor=extract_scale_leaderboard_results,
        max_response_bytes=SCALE_MAX_RESPONSE_BYTES,
        timeout_seconds=SCALE_TIMEOUT_SECONDS,
    )
