# Artificial Analysis Benchmarks

## September 8, 2026 Coverage Review

Added AA-AnalystAgent, AA-Briefcase, AutomationBench-AA, EnterpriseOps-Gym-AA,
GDP.pdf, GPQA Diamond, Harvey LAB-AA, MLCR-AA, MMMU-Pro, tau3-Banking,
Terminal-Bench v2.1, and Terminal-Bench v4.0 after inspecting live JSON-LD
leaderboard rows. These boards use their exact JSON-LD metric keys, not token
counts in adjacent datasets. Scores are fractions converted to percentages,
except AA-Briefcase, which preserves its Elo midpoint. Higher is better.
The registry records each metric key and multiplier explicitly. New boards
currently use published JSON-LD rows only; globally present metadata without
a published board score does not establish coverage.

Fable 5.1 now maps the five explicitly labeled low/medium/high/xhigh/max rows.
The source labels these runs "with fallback"; preserve that harness qualifier
in extracted row names. Openness is model metadata, not task performance, and
legacy boards without current model scores are not added. Existing eval IDs
are preserved; the new Terminal-Bench versions are separate evals.

Current public benchmark IDs:

- `evl_public_aa_apex_agents`
- `evl_public_aa_critpt`
- `evl_public_aa_gdpval`
- `evl_public_aa_hle`
- `evl_public_aa_ifbench`
- `evl_public_aa_intelligence_index`
- `evl_public_aa_itbench`
- `evl_public_aa_long_context_reasoning`
- `evl_public_aa_omniscience`
- `evl_public_aa_scicode`
- `evl_public_aa_tau2_telecom`
- `evl_public_aa_terminalbench_hard`

Sources:

- APEX-Agents-AA: `https://artificialanalysis.ai/evaluations/apex-agents-aa`
- CritPt: `https://artificialanalysis.ai/evaluations/critpt`
- GDPval-AA: `https://artificialanalysis.ai/evaluations/gdpval-aa`
- Humanity's Last Exam: `https://artificialanalysis.ai/evaluations/humanitys-last-exam`
- IFBench: `https://artificialanalysis.ai/evaluations/ifbench`
- Artificial Analysis Intelligence Index:
  `https://artificialanalysis.ai/evaluations/artificial-analysis-intelligence-index`
- ITBench-AA: `https://artificialanalysis.ai/evaluations/itbench-aa`
- AA Long Context Reasoning:
  `https://artificialanalysis.ai/evaluations/artificial-analysis-long-context-reasoning`
- AA-Omniscience: `https://artificialanalysis.ai/evaluations/omniscience`
- SciCode: `https://artificialanalysis.ai/evaluations/scicode`
- tau2-Bench Telecom: `https://artificialanalysis.ai/evaluations/tau2-bench`
- Terminal-Bench Hard:
  `https://artificialanalysis.ai/evaluations/terminalbench-hard`

Extraction:

1. Fetch the Artificial Analysis evaluation HTML.
2. Isolate embedded model metadata objects by `model_url`.
3. Match Dari model slugs through the source-wide mappings in
   `model-mappings.json`.
4. Read the benchmark-specific model-level scalar field.
5. Fall back to the page's JSON-LD dataset rows when the metadata field is not
   present for that benchmark.
6. Skip models with no explicit alias, no matching upstream row, or no numeric
   score field.

Score semantics:

- CritPt, AA Long Context Reasoning, SciCode, Terminal-Bench Hard, Humanity's
  Last Exam, IFBench, tau2-Bench Telecom, ITBench-AA, and APEX-Agents-AA are
  stored as 0-100 percentages, higher is better.
- Artificial Analysis Intelligence Index is stored as the published index score,
  higher is better.
- GDPval-AA is stored as the published Elo-style midpoint score, higher is
  better.
- AA-Omniscience is stored as the published Omniscience index score, which may
  be negative; higher is better.

Caveats:

- Do not map `openai/gpt-5.5-pro` through `openai/gpt-5.5`; those are distinct
  router model slugs.
- Settings rows such as `xhigh`, `high`, `medium`, `max`, `adaptive`,
  `reasoning`, and `non-reasoning` are mapped only after review, with a distinct
  score row for each mapped reasoning level.
- Use the exact setting in the model page title. For example, the current bare
  GPT-5.5 slug is titled `GPT-5.5 (xhigh)`, while the current Fable, Opus,
  adaptive Sonnet, DeepSeek, and GLM slugs are titled `max` variants.
- Claude Sonnet 5 has distinct reviewed slugs for non-reasoning and every
  adaptive effort from `low` through `max`. The non-reasoning row maps to
  `off`; the dateless `claude-sonnet-5` row is the `max` variant.
- Claude Opus 5 and 5.5 have distinct reviewed slugs for adaptive-thinking
  efforts from `low` through `max`; Artificial Analysis currently publishes no
  non-reasoning rows. The dateless `claude-opus-5` and `claude-opus-5-5` rows
  are the respective `max` variants. Opus 5.5 rows are labeled "with fallback";
  preserve that harness qualifier in extracted row names.
- GPT-6 Astra has distinct reviewed slugs for every supported reasoning effort
  from `low` through `max`; the dateless `gpt-6-astra` row is the `max`
  variant. Benchmarks with null Astra score fields remain unmapped on sync.
- GPT-6 Sol and Luna have distinct reviewed slugs for non-reasoning and every
  supported effort from `low` through `max`; the dateless `gpt-6-sol` and
  `gpt-6-luna` rows are their respective `max` variants. Rows without a
  benchmark score remain unmapped on sync.
- GLM 5.3 maps through the exact `glm-5-3` row, which Artificial Analysis
  labels `GLM-5.3 (max)`.
- Grok 4.6 maps through the exact `grok-4-6` row, which Artificial Analysis
  labels `Grok 4.6 (high)` (xAI's documented default), plus the explicitly
  labeled `grok-4-6-medium` and `grok-4-6-xhigh` rows. `grok-4-6-low` exists as
  a model page but publishes no board score, so it is not mapped.
- Grok 4.7 follows the same reviewed layout: the exact `grok-4-7` row (labeled
  `Grok 4.7 (high)`, xAI's documented default), plus the explicitly labeled
  `grok-4-7-medium` and `grok-4-7-xhigh` rows.
- `Claude 4.5 Haiku (Reasoning)` is intentionally unmapped because Artificial
  Analysis does not disclose an exact effort or manual thinking budget for it.
- Artificial Analysis pages include both top-row JSON-LD and a larger embedded
  model metadata payload. The JSON-LD block alone is not enough for the router
  catalog coverage because it only lists the current leaderboard rows.
- Some router models are present globally on Artificial Analysis but have a
  missing/null benchmark-specific field on a given eval page. Those are skipped
  rather than mapped to adjacent model variants.
