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
3. Match Dari model slugs through admin-managed aliases in the
   `public_benchmark_model_aliases` table (scoped to each Scale benchmark).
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
  variants for the same model family, and the strongest reviewed setting is
  mapped.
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
