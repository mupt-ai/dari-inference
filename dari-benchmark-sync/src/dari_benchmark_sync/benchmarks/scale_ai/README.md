# Scale AI Benchmarks

Current public benchmark IDs:

- `evl_public_hil`
- `evl_public_mcp_atlas`
- `evl_public_swe_atlas_refactoring`
- `evl_public_swe_atlas_tw`

Sources:

- HiL-Bench: `https://labs.scale.com/leaderboard/hil`
- MCP Atlas: `https://labs.scale.com/leaderboard/mcp_atlas`
- SWE Atlas - Refactoring: `https://labs.scale.com/leaderboard/sweatlas-refactoring`
- SWE Atlas - Test Writing: `https://labs.scale.com/leaderboard/sweatlas-tw`

Extraction:

1. Fetch the Scale Labs leaderboard HTML.
2. Decode the embedded Next.js `entries` payload. PRBench Finance and Legal
   are tabs of one page (`/leaderboard/prbench`); each eval reads the
   `entries` of its own tab key.
3. Match Dari model slugs through the eval-scoped mappings in
   `model-mappings.json`.
4. Use `score` as the 0-100 score.
5. Ignore confidence intervals for now.
6. Use `createdAt` as the source row date.
7. Skip models with no explicit alias or no matching upstream row; report
   unmatched upstream labels in the sync output.

Score semantics:

- Scale AI benchmark scores configured here are 0-100 percentages, higher is
  better.

Caveats:

- Do not map true model variants that are not exposed by the router catalog. For
  example, `GPT-5.4` is not mapped to `gpt-5.4-mini` or `gpt-5.4-nano`.
- Rows such as `Grok-4.20` are not mapped to `grok-4.3` because those are
  different versioned model names.
- Rows with `(max)`, `(high)`, `(thinking)`, or `(xhigh)` are treated as setting
  variants for the same model family, with a distinct score row for each mapped
  reasoning level.
- Bare rows are not assigned an effort merely from a model-family default when
  Scale does not publish the run configuration.
- SWE Atlas Sonnet 4.6 Claude Code rows are mapped to `high`, matching Scale's
  published QnA settings and the current Claude Code default. The bare Opus 4.8
  Claude Code refactoring row is also `high`; Scale labels its distinct
  `xhigh` runs explicitly.
- MCP Atlas uses default model configuration. Fable 5 therefore maps to its
  documented default of `high`, while GPT-5.6 Sol maps to its default of
  `medium`.
- Deprecated Haiku 4.5 remains excluded, including its MCP Atlas rows. The
  October 15, 2026 review found a bare Haiku 5.5 HLE row but no published
  exact reasoning setting; it remains unmapped rather than assuming an effort.
- Muse Spark 1.1 maps on the SWE Atlas boards where Scale labels the run
  `xHigh` explicitly, and on MCP Atlas at its documented default of `medium`.
  Its starred SWE-Bench Pro rows stay unmapped, so those boards are not
  configured until a verified thinking setting is available.
- DeepSeek V4 Pro Mini-SWE-Agent rows remain unmapped for the same reason as
  GLM 5.2: Scale does not publish whether the run used `high` or `max`.
- GLM 5.2 Mini-SWE-Agent rows map to `high`. Scale does not publish whether the
  run used `high` or `max`, so this is a reviewed assumption rather than a
  stated setting, following the same convention as the bare Claude Code rows
  above: an unlabeled row is the harness default, and Scale labels a distinct
  higher setting explicitly. Revisit if Scale publishes the run config.
- HiL-Bench is the exception where the published runner passes no reasoning
  override: each model uses its API default. GPT-5.5 → `medium`, Claude
  Fable 5 → `high`, GPT-5.6 Sol → `medium`, GLM 5.2 → `max`, and Opus 4.8
  runs with thinking disabled (`off`) because adaptive thinking must be enabled
  explicitly. These mappings should be revisited if HiL publishes model-specific
  run overrides.
- The HiL `GLM 5.2` label is a bare model name with no Mini-SWE-Agent harness
  suffix, distinct from the GLM Mini-SWE-Agent rows left unmapped elsewhere.
- SWE-Bench Pro Public currently has no included router-catalog row with a
  verified exact thinking setting. That board and the private-set board are
  not configured until a catalog model has a verified mapping.
- Rows include harness labels such as Claude Code, Codex, Codex CLI, Gemini CLI,
  Mini-SWE, and Mini-SWE-Agent. Treat these as benchmark execution settings, not
  as separate router model IDs.
- Do not map near-family rows unless the mapping is intentionally reviewed. For
  example, `Claude Sonnet 4` should not be mapped to `claude-sonnet-4-5`, and
  `o3-pro` should not be mapped to `o3`.
- The Scale tables include confidence intervals. The sync intentionally ignores
  them until eval scores support uncertainty.
- September 8, 2026 live entries include Opus 5 xhigh on MCP Atlas, SWE Atlas
  QnA, and Test Writing, plus Fable 5.1 xhigh on all three SWE Atlas boards.
  Those exact setting-bearing rows are now mapped.

## Additional Reviewed Boards

DrugDiscoveryBench, EnigmaEval, PRBench Finance, PRBench Legal, and Humanity's
Last Exam now have registered evals with explicit setting-bearing aliases. These
preserve the published `score` percentage, higher is better. Source URLs and IDs are in `../registry.py`.

DrugDiscoveryBench uses Sonnet 5's mini-SWE-agent max row, not its distinct
Claude Code max row; two harnesses cannot claim the same model/effort pair.
Humanity's Last Exam maps Sonnet 5.5 through its explicit `Sonnet 5.5 (xhigh)`
row.
Bare HiL and MCP Fable 5.1 rows, the HiL `Claude Fable 5.2 (*public set only)`
row (a different task subset), the bare PRBench `claude-fable-5-2` rows (no
published setting), safety/risk benchmarks with different score
directions, and boards without verified catalog-model settings remain excluded
from these additions. No Astra entry was found in the inspected Scale entries.

## October 5, 2026 Removals

SWE Atlas - Codebase QnA (`sweatlas-qna` returns 404) and Humanity's Last Exam
Text Only (the page no longer publishes leaderboard entries) were removed. The
sync soft-deletes their evals.

## December 5, 2026 Current-Model Mappings

Scale had published rows for the current catalog that no alias claimed, so
HiL-Bench, MCP Atlas, DrugDiscoveryBench, PRBench Finance, and PRBench Legal
showed no scores. Mapped now, each by its exact setting-bearing label:
Claude Opus/Sonnet/Haiku 5.5, Fable 5.2, GPT-6 Luna through GPT-6.2 Astra and
Sol, Gemini 4 (all four sizes, including Neon), Muse, Grok 4.7, and Kimi K3.1
Pro. Bare `GLM 5.3` and `GLM 5.3 Flash` follow the GLM 5.2 conventions above
(`max` on HiL and MCP Atlas, `high` on Mini-SWE-Agent boards).

Left unmapped: bare rows whose default setting is not documented (Opus 5.5,
Grok 4.7, Muse, and DeepSeek V4.1 Flash on HiL; Opus 5.5 and Gemini 4 Argon on
MCP Atlas; Muse Spark Open on DrugDiscoveryBench), and `xhigh` rows for models
whose catalog levels have no `xhigh` (GLM 5.3, GLM 5.3 Flash, DeepSeek V4.1
Flash, Kimi K3.1 Pro). SWE Atlas Refactoring and Test Writing, and EnigmaEval,
publish no row for a current model.
