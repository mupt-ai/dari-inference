# Scale AI Benchmarks

Current public benchmark IDs:

- `evl_public_hil`
- `evl_public_mcp_atlas`
- `evl_public_swe_bench_pro_private`
- `evl_public_swe_bench_pro_public`
- `evl_public_swe_atlas_qna`
- `evl_public_swe_atlas_refactoring`
- `evl_public_swe_atlas_tw`

Sources:

- HiL-Bench: `https://labs.scale.com/leaderboard/hil`
- MCP Atlas: `https://labs.scale.com/leaderboard/mcp_atlas`
- SWE-Bench Pro Private: `https://labs.scale.com/leaderboard/swe_bench_pro_private`
- SWE-Bench Pro Public: `https://labs.scale.com/leaderboard/swe_bench_pro_public`
- SWE Atlas - Codebase QnA: `https://labs.scale.com/leaderboard/sweatlas-qna`
- SWE Atlas - Refactoring: `https://labs.scale.com/leaderboard/sweatlas-refactoring`
- SWE Atlas - Test Writing: `https://labs.scale.com/leaderboard/sweatlas-tw`

Extraction:

1. Fetch the Scale Labs leaderboard HTML.
2. Decode the embedded Next.js `entries` payload.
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
- SWE-Bench Pro scorecards report public/private-set resolve rates.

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
- Haiku is intentionally excluded from public eval coverage, including its MCP
  Atlas and SWE-Bench Pro Public rows.
- Muse Spark 1.1 maps on the SWE Atlas boards where Scale labels the run
  `xHigh` explicitly, and on MCP Atlas at its documented default of `medium`.
  Its starred SWE-Bench Pro rows stay unmapped with the rest of that board.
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
  verified exact thinking setting. Its empty mapping is allowed so a sync can
  retire the excluded Haiku score without failing the full benchmark sync.
- Rows include harness labels such as Claude Code, Codex, Codex CLI, Gemini CLI,
  Mini-SWE, and Mini-SWE-Agent. Treat these as benchmark execution settings, not
  as separate router model IDs.
- Do not map near-family rows unless the mapping is intentionally reviewed. For
  example, `Claude Sonnet 4` should not be mapped to `claude-sonnet-4-5`, and
  `o3-pro` should not be mapped to `o3`.
- Scale marks some SWE-Bench Pro Public rows with `*` for mini-SWE-agent
  harness. Other rows may come from the broader Scale SWE-Bench Pro leaderboard
  setup, so treat that scorecard as Scale's public leaderboard rather than one
  uniform harness.
- The Scale tables include confidence intervals. The sync intentionally ignores
  them until eval scores support uncertainty.
- Current SWE-Bench Pro private-set router-model coverage is sparse. Keep
  unmapped rows unmapped unless the source clearly identifies the same exposed
  router model.
- None of the configured Scale leaderboards currently publishes a Claude
  Sonnet 5 or Claude Opus 5 row, so there are no Scale mappings for them yet.
- Kimi K3 always reasons and accepts only `low`, `high`, and `max` effort.
  MCP Atlas publishes a `kimi-k3 (max)` row, which maps to `max`. No other
  Scale benchmark currently includes a K3 row.
