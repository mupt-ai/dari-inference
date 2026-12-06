# Artificial Analysis Benchmarks

## September 8, 2026 Coverage Review

Added AA-AnalystAgent, AA-Briefcase, AutomationBench-AA, EnterpriseOps-Gym-AA,
GDP.pdf, GPQA Diamond, Harvey LAB-AA, MLCR-AA, MMMU-Pro, tau3-Banking,
Terminal-Bench v2.1, and Terminal-Bench v4.0 after inspecting live leaderboard
rows. These boards use their exact model-record score fields (listed under
Extraction), not token counts or breakdowns. Scores are fractions converted to
percentages, except AA-Briefcase, which preserves its overall Elo. Higher is
better.
The registry records each metric key and multiplier explicitly.

Fable 5.1 now maps the five explicitly labeled low/medium/high/xhigh/max rows.
The source labels these runs "with fallback"; preserve that harness qualifier
in extracted row names. Fable 5.2 maps the same five rows; the November 12,
2026 review confirmed the dateless `claude-fable-5-2` row is titled
`Claude Fable 5.2 (max)`. Openness is model metadata, not task performance, and
legacy boards without current model scores are not added. Existing eval IDs
are preserved; the new Terminal-Bench versions are separate evals.

The November 17, 2026 review mapped GPT-6.2 Astra's medium/high/xhigh rows and
its dateless `gpt-6-2-astra` row, titled `GPT-6.2 Astra (Max)`. GPT-6.2 Sol has
only the dateless `gpt-6-2-sol` row, titled `GPT-6.2 Sol (Max)`, so only max is
mapped until Artificial Analysis publishes its other efforts.

Artificial Analysis stopped publishing IFBench, tau2-Bench Telecom,
Terminal-Bench Hard, and APEX-Agents-AA for current models (December 5, 2026:
no mapped current model has any of those fields), so those four evals were
removed and the sync soft-deletes them. Terminal-Bench 4.1 (the same 66 tasks as
4.0, scored with updated verifiers) is a separate eval.

The December 5, 2026 review mapped Gemini 4 Neon, Hydrogen, Carbon, and Argon
at the efforts AA publishes (`gemini-4-<size>-<effort>`; the bare slug is the
highest published effort).

Current public benchmark IDs:

- `evl_public_aa_critpt`
- `evl_public_aa_gdpval`
- `evl_public_aa_hle`
- `evl_public_aa_intelligence_index`
- `evl_public_aa_itbench`
- `evl_public_aa_long_context_reasoning`
- `evl_public_aa_omniscience`
- `evl_public_aa_scicode`

Sources:

- CritPt: `https://artificialanalysis.ai/evaluations/critpt`
- GDPval-AA: `https://artificialanalysis.ai/evaluations/gdpval-aa`
- Humanity's Last Exam: `https://artificialanalysis.ai/evaluations/humanitys-last-exam`
- Artificial Analysis Intelligence Index:
  `https://artificialanalysis.ai/evaluations/artificial-analysis-intelligence-index`
- ITBench-AA: `https://artificialanalysis.ai/evaluations/itbench-aa`
- AA Long Context Reasoning:
  `https://artificialanalysis.ai/evaluations/artificial-analysis-long-context-reasoning`
- AA-Omniscience: `https://artificialanalysis.ai/evaluations/omniscience`
- SciCode: `https://artificialanalysis.ai/evaluations/scicode`

Extraction:

1. Fetch Artificial Analysis model pages,
   `https://artificialanalysis.ai/models/<slug>`, once per sync for every eval
   that reads them. Since September 28, 2026, leaderboard pages embed only
   their chart-default models and move the full dataset into an encrypted
   manifest. Since about November 15, 2026, a model page no longer embeds every
   model either: it carries the scorecards of its own model, that model's
   other reasoning settings, and a default comparison set. So the sync reads
   the page of each mapped slug that no earlier page covered (21 pages for
   101 mapped slugs on November 18, 2026). A mapped slug whose page returns
   404 has no scores.
2. Decode the Next.js flight chunks and read each page's embedded
   `"initialModels"` array.
3. Match Dari model slugs through the source-wide mappings in
   `model-mappings.json`.
4. Read each eval's reviewed score field. Every field was checked against the
   leaderboard's own headline score on September 28, 2026:
   `critpt`, `gdpval`, `hle`, `intelligenceIndex`, `itBenchSre`, `lcr`,
   `omniscience`, `scicode`,
   `analystAgent` (pass^5), `briefcaseBreakdown.overall.elo`,
   `automationBenchPartialScore`, `enterpriseOpsGym`, `gdpPdfAllPass`, `gpqa`,
   `harveyLab`, `mlcrOverall`, `mmmuPro`, `tauBanking`, `terminalBench21`,
   `terminalBench40`, and `terminalBench41`.
5. Skip models with no explicit alias or no numeric score field, and skip
   Intelligence Index values Artificial Analysis marks
   `intelligenceIndexIsEstimated`: those are imputed, not measured.
6. Where the scorecard's `intelligenceIndexEvaluations` entry matches the
   benchmark slug, store its published `costPerTask` as USD per task. Leave
   missing costs absent rather than estimating from token pricing.
7. Report unclaimed scored slugs as unmapped only for non-deprecated models.
   Only models on the pages read are seen, so a new model surfaces once it
   joins the default comparison set or shares a page with a mapped model.

Score semantics:

- CritPt, AA Long Context Reasoning, SciCode, Humanity's Last Exam, and
  ITBench-AA are stored as 0-100 percentages, higher is better.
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
- GPT-6.1 Sol has reviewed slugs for every effort from `low` through `xhigh`,
  plus the dateless `gpt-6-1-sol` row, titled `GPT-6.1 Sol (Max)`, which maps
  to `max`. Artificial Analysis publishes no non-reasoning row, so none is
  mapped.
- Muse Ember has two reviewed rows: the dateless `muse-ember` slug, titled
  `Muse Ember (max)`, maps to `max`, and `muse-ember-xhigh`, titled
  `Muse Ember (xhigh)`, maps to `xhigh`. Artificial Analysis publishes no
  separate non-reasoning row; its page says one "may also exist", so none is
  mapped.
- Kimi K3.1 Pro maps only its dateless `kimi-k3-1-pro` row, which the
  November 14, 2026 page data records with effort `max`, to `max`. Muse Spark
  Open maps its `muse-spark-open` row, titled `Muse Spark Open (xhigh)`, to
  `xhigh`. Neither model publishes other effort rows.
- Use the exact setting in the model page title. For example, the current bare
  GPT-5.5 slug is titled `GPT-5.5 (xhigh)`, while the current Fable, Opus,
  adaptive Sonnet, DeepSeek, and GLM slugs are titled `max` variants.
- Claude Sonnet 5 has distinct reviewed slugs for non-reasoning and every
  adaptive effort from `low` through `max`. The non-reasoning row maps to
  `off`; the dateless `claude-sonnet-5` row is the `max` variant.
- Claude Sonnet 5.5 cannot disable thinking, so it has reviewed slugs for
  `low` through `xhigh` plus the dateless `claude-sonnet-5-5` `max` variant.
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
- Grok 4.7 maps the explicitly labeled `grok-4-7-high` row to `high` and the
  dateless `grok-4-7` row, which Artificial Analysis relabeled
  `Grok 4.7 (xhigh)` on September 28, 2026, to `xhigh`. No medium row is
  published.
- Claude Haiku 5.5 has five reviewed effort rows (`low`, `medium`, `high`,
  `xhigh`, and `max`), verified against the live scorecards on October 15,
  2026. The dateless `claude-haiku-5-5` row is explicitly labeled `max`.
  Missing benchmark-specific scores remain skipped.
- DeepSeek V4.1 Flash 1017 maps only its exact `deepseek-v4-1-flash-1017`
  slug, labeled `max`; the previous V4.1 Flash and dated V4 Flash snapshot
  remain separate rows.
- `Claude 4.5 Haiku (Reasoning)` is intentionally unmapped because Artificial
  Analysis does not disclose an exact effort or manual thinking budget for it.
- Some router models are present globally on Artificial Analysis but have a
  missing/null benchmark-specific field on a given eval page. Those are skipped
  rather than mapped to adjacent model variants.
