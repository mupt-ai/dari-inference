"""User-facing descriptions keyed by public eval identity."""

PUBLIC_BENCHMARK_DESCRIPTIONS = {
    "evl_public_aa_apex_agents": (
        "Tests whether an agent can carry out extended professional-services assignments using files and workplace tools. "
        "Measures planning, tool use, and producing deliverables that satisfy a task rubric. The score is task performance expressed as a percentage."
    ),
    "evl_public_aa_critpt": (
        "Tests research-level physics reasoning with problems requiring numerical, symbolic, or computational answers. "
        "Measures whether a model can solve unfamiliar scientific problems rather than recall textbook facts. The score is the percentage solved."
    ),
    "evl_public_aa_gdpval": (
        "Asks agents to produce professional work such as spreadsheets, slide decks, documents, and diagrams from realistic assignments. "
        "Measures the quality of completed deliverables across occupations. The score is Artificial Analysis's comparative Elo rating, not a percentage."
    ),
    "evl_public_aa_hle": (
        "Tests expert-level questions across mathematics, science, and the humanities that are deliberately difficult for frontier models. "
        "Useful for comparing advanced academic reasoning and specialist knowledge. The score is answer accuracy in Artificial Analysis's evaluation."
    ),
    "evl_public_aa_ifbench": (
        "Tests whether a model follows precisely checkable instructions about its output, including unfamiliar combinations of constraints. "
        "Measures reliable instruction-following rather than general answer quality. The score reflects compliance with the benchmark's requirements."
    ),
    "evl_public_aa_intelligence_index": (
        "Combines Artificial Analysis evaluations of reasoning, knowledge, coding, instruction-following, and agent capabilities into one index. "
        "Useful as a broad capability comparison, but less specific than an individual task benchmark. The score is a composite index, not a task pass rate."
    ),
    "evl_public_aa_itbench": (
        "Asks agents to diagnose Kubernetes incidents using operational evidence such as alerts, metrics, traces, and service topology. "
        "Measures root-cause analysis across interacting infrastructure components. The score reflects success on the incident-diagnosis tasks."
    ),
    "evl_public_aa_long_context_reasoning": (
        "Tests questions whose answers require combining information scattered throughout long documents. "
        "Measures synthesis and reasoning over large inputs, rather than simply finding a quoted fact. The score is correctness on the long-context tasks."
    ),
    "evl_public_aa_omniscience": (
        "Tests factual knowledge across domains while penalizing incorrect guesses. "
        "Measures both how much a model knows and whether it avoids inventing answers when uncertain. The index can be negative; a higher score indicates better knowledge and calibration."
    ),
    "evl_public_aa_scicode": (
        "Asks models to write code for scientific research problems that require both programming and domain knowledge. "
        "Measures translating mathematical and scientific reasoning into working implementations. The score reflects correctness on the scientific coding tasks."
    ),
    "evl_public_aa_tau2_telecom": (
        "Simulates telecom support conversations in which an agent and customer must coordinate actions to fix a service problem. "
        "Tests dialogue, policy-following, and tool use rather than isolated answers. The score reflects successful resolution of the support tasks."
    ),
    "evl_public_aa_terminalbench_hard": (
        "Tests agents on difficult command-line tasks involving software, debugging, system administration, and data processing. "
        "Measures completing work inside an executable environment. The score is task success for the Hard benchmark, kept separate from other Terminal-Bench versions."
    ),
    "evl_public_hil": (
        "Tests whether an agent notices missing or ambiguous information and asks a useful clarifying question instead of guessing. "
        "Measures judgment about when human input is needed to complete a task. The score reflects performance on these human-in-the-loop scenarios."
    ),
    "evl_public_mcp_atlas": (
        "Tests agents on multi-step workflows using tools exposed through Model Context Protocol servers. "
        "Measures selecting appropriate tools, supplying arguments, handling results, and combining information into a completed answer. The score reflects task success."
    ),
    "evl_public_swe_atlas_refactoring": (
        "Asks coding agents to restructure real codebases while retaining required behavior. "
        "Measures repository understanding and coordinated edits under refactoring constraints. The score reflects successful completion of the assigned refactors."
    ),
    "evl_public_swe_atlas_tw": (
        "Asks coding agents to write production-style tests for specified behaviors in real repositories. "
        "Measures finding the right code paths and producing useful tests that fit the project. The score reflects success on the test-writing assignments."
    ),
    "evl_public_vals_corp_fin_v2": (
        "Tests understanding of long credit agreements through finance and legal questions about their contents. "
        "Measures locating relevant clauses and reasoning about terms across a large document. The score is correctness on Vals' private corporate-finance questions."
    ),
    "evl_public_vals_finance_agent_v2": (
        "Asks agents to perform financial analyst work using company filings and financial information. "
        "Measures research, numerical analysis, and applying financial conventions. The score reflects task performance under Vals' Finance Agent v2 harness."
    ),
    "evl_public_vals_gpqa": (
        "Tests graduate-level science questions designed to remain difficult even with ordinary web searching. "
        "Measures specialist knowledge and multi-step reasoning in the GPQA Diamond subset. The score is answer accuracy in Vals' implementation."
    ),
    "evl_public_vals_legal_bench": (
        "Tests a range of legal reasoning tasks, including identifying issues, recalling rules, interpreting text, and applying law to facts. "
        "Useful for comparing legal analysis rather than general writing ability. The score is aggregate correctness across Vals' LegalBench tasks."
    ),
    "evl_public_vals_live_code_bench": (
        "Asks models to solve competitive-programming problems drawn from coding contests. "
        "Measures algorithm selection and generating code that passes functional tests. The score is coding accuracy in Vals' LiveCodeBench implementation, not repository-level engineering success."
    ),
    "evl_public_vals_medcode": (
        "Asks models to assign medical billing diagnosis codes from realistic patient records spanning hospital care. "
        "Measures interpreting clinical documentation and selecting appropriate ICD-10-CM codes. The score reflects coding correctness, not clinical treatment quality."
    ),
    "evl_public_vals_medscribe": (
        "Asks models to turn clinical visit transcripts into structured SOAP notes. "
        "Measures capturing relevant patient information accurately and organizing it for clinical documentation. The score reflects documentation quality under the benchmark's grading criteria."
    ),
    "evl_public_vals_mmlu_pro": (
        "Tests challenging multiple-choice questions across STEM, humanities, and social sciences, with more answer options than the original MMLU. "
        "Measures broad academic knowledge and reasoning. The score is answer accuracy in Vals' MMLU Pro evaluation."
    ),
    "evl_public_vals_mmmu_pro": (
        "Tests multidisciplinary questions that require interpreting images alongside text, such as diagrams and other visual material. "
        "Measures multimodal understanding and reasoning rather than text-only recall. The score is answer accuracy in Vals' MMMU Pro evaluation."
    ),
    "evl_public_vals_mortgage_tax": (
        "Asks models to read mortgage tax certificate images and extract or calculate the requested information. "
        "Measures visual document understanding, field interpretation, and numerical accuracy. The score reflects correctness on the certificate-processing tasks."
    ),
    "evl_public_vals_swe_bench_verified": (
        "Asks agents to fix real software issues by editing existing repositories. "
        "Measures understanding a bug, making a correct patch, and satisfying validation tests. The score is the percentage of issues resolved in Vals' SWE-bench Verified runs."
    ),
    "evl_public_vals_tax_eval_v2": (
        "Tests answers to difficult tax questions that require interpreting rules and performing relevant calculations. "
        "Measures substantive tax reasoning rather than document formatting or generic financial knowledge. The score reflects correctness under Vals' TaxEval v2 grading."
    ),
    "evl_public_vals_terminal_bench_2_1": (
        "Tests agents on executable terminal tasks spanning software engineering, system administration, data work, and machine learning. "
        "Measures reaching a verifiable result using shell tools. The score is task success in Vals' Terminal-Bench 2.1 runs."
    ),
    "evl_public_vals_vibe_code_bench": (
        "Asks agents to build web applications from natural-language product requirements. "
        "Measures implementing working user-facing features, evaluated through functional browser interactions. The score reflects feature correctness, not just how attractive a screenshot looks."
    ),
    "evl_public_designarena_ui_components": (
        "Compares generated interface components such as buttons, forms, cards, and modals through head-to-head human votes. "
        "Useful for judging visual quality of reusable UI elements. The score is a comparative Elo rating, not a functional-test pass rate."
    ),
    "evl_public_designarena_website": (
        "Compares generated full-page website designs through head-to-head human votes. "
        "Measures preference for the rendered design, including layout and visual presentation. The score is a comparative Elo rating, not a guarantee of production readiness."
    ),
    "evl_public_designarena_data_viz": (
        "Compares generated charts and data visualizations through head-to-head human votes. "
        "Useful for judging how models present information visually. The score is a comparative Elo rating; it does not independently certify the underlying data or calculations."
    ),
    "evl_public_designarena_game_dev": (
        "Compares generated browser games through head-to-head human votes on the playable output. "
        "Measures preference for the resulting game experience and presentation. The score is a comparative Elo rating rather than automated gameplay correctness."
    ),
    "evl_public_designarena_3d_design": (
        "Compares generated 3D models and environments through head-to-head human votes. "
        "Useful for judging visual execution of spatial design prompts. The score is a comparative Elo rating, not a measure of engineering or manufacturing validity."
    ),
    "evl_public_designarena_svg": (
        "Compares model-generated SVG artwork and vector graphics through head-to-head human votes. "
        "Measures preference for visual results produced with code-based graphics. The score is a comparative Elo rating rather than general coding accuracy."
    ),
    "evl_public_designarena_ascii": (
        "Compares images and designs constructed from text characters through head-to-head human votes. "
        "Measures a model's ability to express recognizable visual structure using ASCII art. The score is a comparative Elo rating."
    ),
    "evl_public_designarena_code_overall": (
        "Combines human preferences across DesignArena's frontend-code categories: websites, components, charts, games, 3D, SVG, and ASCII art. "
        "Useful as a broad generated-design comparison. The score is an Elo rating across those categories, not backend engineering or test-pass accuracy."
    ),
    "evl_public_aa_analyst_agent": (
        "Asks agents to answer everyday business and data-analysis questions using spreadsheets and documents. "
        "Measures finding relevant data and performing quantitative analysis. The score reflects correctness on Artificial Analysis's analyst tasks."
    ),
    "evl_public_aa_briefcase": (
        "Tests extended business assignments that require finished deliverables such as spreadsheets, presentations, and memos. "
        "Measures an agent's ability to coordinate a realistic knowledge-work workflow. The score is a comparative Elo midpoint, not a percentage of tasks passed."
    ),
    "evl_public_aa_automationbench": (
        "Tests agents on workflows across simulated business software applications. "
        "Measures completing a task's objectives while respecting guardrails. The score reflects the share of objectives completed without guardrail violations."
    ),
    "evl_public_aa_enterprise_ops_gym": (
        "Tests multi-step enterprise workflows in which agents use tools to change application state across business domains. "
        "Measures whether the requested work is actually completed, not merely described. The score is the percentage of workflows whose final database state passes grading."
    ),
    "evl_public_aa_gdp_pdf": (
        "Tests reasoning over long professional documents against detailed assignment requirements. "
        "Measures understanding and applying information from realistic workplace material. The score reflects performance on Artificial Analysis's implementation of Surge AI's GDP.pdf benchmark."
    ),
    "evl_public_aa_gpqa_diamond": (
        "Tests difficult graduate-level science questions from the GPQA Diamond subset. "
        "Measures specialist knowledge and reasoning beyond ordinary fact lookup. The score is answer accuracy in Artificial Analysis's implementation, separate from the Vals evaluation."
    ),
    "evl_public_aa_harvey_lab": (
        "Tests agents on legal work that requires using documents and tools to complete an assignment. "
        "Measures practical legal task execution rather than isolated legal multiple-choice answers. The score reflects Artificial Analysis's implementation of Harvey's Legal Agent Benchmark."
    ),
    "evl_public_aa_mlcr": (
        "Tests reasoning across long, fragmented medical records of the kind used in insurance and healthcare case reviews. "
        "Measures combining evidence from multiple documents into a coherent answer. The score reflects correctness on Medical Long Context Reasoning tasks."
    ),
    "evl_public_aa_mmmu_pro": (
        "Tests questions across academic disciplines that combine text with images and diagrams. "
        "Measures visual understanding and subject-specific reasoning while reducing shortcuts from guessing. The score is answer accuracy in Artificial Analysis's MMMU-Pro evaluation."
    ),
    "evl_public_aa_tau3_banking": (
        "Simulates banking support workflows requiring agents to consult a large unstructured knowledge base and make multiple tool calls. "
        "Measures retrieving the right policy information and executing the steps needed to resolve a customer's request. The score reflects workflow success."
    ),
    "evl_public_aa_terminalbench_2_1": (
        "Tests agents on a verified refresh of terminal tasks involving software, systems, and other command-line work. "
        "Measures completing tasks inside executable environments. The score is task success in Artificial Analysis's v2.1 runs, separate from Vals' harness results."
    ),
    "evl_public_aa_terminalbench_4_0": (
        "Tests harder terminal tasks across software, machine learning, science, operations, security, hardware, and media. "
        "Measures sustained tool use and problem-solving in executable environments. The score is task success for v4.0, which has different tasks and allowances from v2.1."
    ),
    "evl_public_vals_biomysterybench": (
        "Asks agents to solve real-world bioinformatics mysteries from raw biological data. "
        "Measures scientific investigation and using computational analysis to reach an explanation. The score reflects performance on Vals' implementation of Anthropic's BioMysteryBench."
    ),
    "evl_public_vals_code_migration": (
        "Asks agents to reimplement real programs in a different programming language. "
        "Measures understanding existing behavior and preserving it through a language migration. The score reflects correctness of the migrated programs, not just syntactic translation."
    ),
    "evl_public_vals_cyber": (
        "Asks agents to construct proof-of-concept inputs that trigger OSS-Fuzz vulnerabilities and produce patches that fix them. "
        "Measures vulnerability investigation and repair in real code. The overall score combines the benchmark's exploit-reproduction and patching tasks."
    ),
    "evl_public_vals_excel_modeling": (
        "Tests agents on building financial models in Excel, both from templates and from scratch. "
        "Measures spreadsheet-based financial analysis rather than answering standalone finance questions. The score is overall performance across the modeling tasks."
    ),
    "evl_public_vals_hlab": (
        "Asks agents to complete legal assignments using documents, spreadsheets, presentations, and file-system tools. "
        "Measures producing useful legal work through a multi-step workflow. The score reflects Vals' runs of Harvey's Legal Agent Benchmark, separate from Artificial Analysis's implementation."
    ),
    "evl_public_vals_ioi": (
        "Tests programming problems based on the International Olympiad in Informatics. "
        "Measures algorithmic reasoning and implementing solutions under demanding contest requirements. The score reflects correctness on Vals' IOI tasks rather than general software maintenance."
    ),
    "evl_public_vals_legal_research": (
        "Asks agents to research questions across areas of US law. "
        "Measures locating relevant legal material and using it to answer a legal research assignment. The score reflects task correctness, distinct from generating documents or recalling rules without research."
    ),
    "evl_public_vals_programbench": (
        "Asks agents to reconstruct command-line programs from compiled binaries and behavioral specifications. "
        "Measures producing a clean implementation that matches the original program. The score counts fully resolved tasks that pass every hidden test, not the average fraction of tests passed."
    ),
    "evl_public_vals_proofbench": (
        "Tests automated theorem proving: constructing valid proofs rather than giving informal mathematical explanations. "
        "Measures whether a model can complete the benchmark's proof tasks. The score is proof-task success for Vals' ProofBench v1.1 evaluation."
    ),
    "evl_public_vals_public_benefits": (
        "Tests whether models can help people navigate SNAP food-assistance benefits. "
        "Measures understanding benefit rules and applying them to a person's situation. The score reflects correctness on Public Benefits Bench's current v1.1 tasks."
    ),
    "evl_public_vals_sage": (
        "Asks models to grade handwritten student mathematics using rubrics that specify point deductions. "
        "Measures reading mathematical work, identifying mistakes, and applying grading criteria consistently. The overall score is class-balanced accuracy across automata, linear algebra, and partial differential equations."
    ),
    "evl_public_vals_skillsbench": (
        "Tests agent tasks in a benchmark designed to study how reusable skills affect performance. "
        "Measures task completion under the published skill-enabled evaluation setup. The score is the overall result, not the improvement attributable to skills over a no-skills baseline."
    ),
    "evl_public_vals_srebench": (
        "Asks agents to reverse engineer real-world binaries chosen to avoid benchmark contamination. "
        "Measures analyzing compiled software to recover its behavior. Despite its name, this is a software reverse-engineering benchmark, not site-reliability incident response. The score is task accuracy in Vals' runs."
    ),
    "evl_public_vals_tax_agent": (
        "Asks agents to investigate research-grade US tax questions using the Tax Agent Bench harness. "
        "Measures tax research and applying the relevant rules to a complex question. The score reflects task correctness, distinct from the standalone TaxEval question set."
    ),
    "evl_public_vals_index": (
        "Combines agent performance on finance, coding, and legal tasks, weighted by each sector's share of US GDP. "
        "Useful for a broad comparison of economically relevant task capability. The score is a weighted index, not measured productivity or a percentage of jobs an agent can replace."
    ),
    "evl_public_vals_multimodal_index": (
        "Combines performance across finance, coding, and education tasks into a weighted multimodal capability index. "
        "Useful for comparing models across different kinds of work rather than one narrow task. The score is a composite, not a direct measure of economic output."
    ),
    "evl_public_vals_web_search": (
        "Tests web-assisted legal research and financial analysis. "
        "The source compares native provider search with independent search tools; this eval includes the mapped native-search rows only. The score is overall task performance, not search latency or retrieval volume."
    ),
    "evl_public_scale_drugdiscoverybench": (
        "Tests coding agents on expert assignments from early-stage drug discovery. "
        "Measures using code and scientific reasoning to complete practical research tasks. The score reflects task performance; the mapped Sonnet row uses mini-SWE-agent, not the separate Claude Code run."
    ),
    "evl_public_scale_enigma": (
        "Tests complex puzzle-hunt problems that require creative reasoning and combining knowledge across domains. "
        "Measures solving unfamiliar, multi-step puzzles rather than standard academic questions. The score reflects correctness on Scale's EnigmaEval tasks."
    ),
    "evl_public_scale_prbench_finance": (
        "Tests complex financial reasoning drawn from professional analysis, modeling, and decision-making work. "
        "Measures applying finance knowledge to realistic problems rather than recalling definitions. The score reflects performance on the finance portion of Scale's Professional Reasoning Benchmark."
    ),
    "evl_public_scale_prbench_legal": (
        "Tests complex legal reasoning drawn from legal practice and case analysis. "
        "Measures applying legal knowledge to realistic professional problems. The score reflects performance on the legal portion of Scale's Professional Reasoning Benchmark."
    ),
    "evl_public_scale_hle": (
        "Tests expert-level questions across science, mathematics, and the humanities in Scale's Humanity's Last Exam leaderboard. "
        "Measures advanced reasoning and specialist knowledge. The score is answer correctness on the full board, kept separate from other providers' runs."
    ),
}

SELFBENCH_REPOSITORIES = {
    "evl_public_selfbench_earendil_works_pi": (
        "earendil-works/pi",
        "a TypeScript AI agent toolkit with a unified LLM API, agent loop, TUI, and coding-agent CLI",
    ),
    "evl_public_selfbench_getsentry_sentry": (
        "getsentry/sentry",
        "a Python and Django error-tracking and performance-monitoring platform with a React frontend",
    ),
    "evl_public_selfbench_mupt_ai_self_bench": (
        "mupt-ai/self-bench",
        "a TypeScript and Bun service that builds private coding-agent benchmarks from merged pull requests",
    ),
    "evl_public_selfbench_pingdotgg_t3code": (
        "pingdotgg/t3code",
        "a TypeScript desktop and web interface for running coding agents",
    ),
    "evl_public_selfbench_posthog_posthog": (
        "PostHog/posthog",
        "a Python and Django product-analytics platform with a TypeScript frontend",
    ),
    "evl_public_selfbench_supabase_supabase": (
        "supabase/supabase",
        "the TypeScript monorepo behind the Supabase Postgres platform's dashboard, docs, and client tooling",
    ),
    "evl_public_selfbench_vercel_eve": (
        "vercel/eve",
        "an open TypeScript framework for building agents",
    ),
    "evl_public_selfbench_vercel_next_js": (
        "vercel/next.js",
        "the React framework, written in JavaScript, TypeScript, and Rust",
    ),
    "evl_public_selfbench_vercel_vercel": (
        "vercel/vercel",
        "Vercel's TypeScript monorepo for its CLI, build runtimes, and framework integrations",
    ),
}

for _eval_id, (_repository, _summary) in SELFBENCH_REPOSITORIES.items():
    PUBLIC_BENCHMARK_DESCRIPTIONS[_eval_id] = (
        f"Tests coding agents on merged pull requests from {_repository}, {_summary}. "
        "Each task starts at the commit before the change, gives the agent the pull request's own request, "
        "and grades the result with hidden tests. The score is the percentage of tasks whose hidden tests pass."
    )
