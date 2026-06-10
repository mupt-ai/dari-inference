# SWE Atlas - Refactoring

Current public benchmark ID:

`evl_public_swe_atlas_refactoring`

User-facing display name:

`SWE Atlas - Refactoring`

Source:

`https://labs.scale.com/leaderboard/sweatlas-refactoring`

Extraction:

1. Fetch the Scale Labs leaderboard HTML.
2. Decode the embedded Next.js `entries` payload.
3. Match Dari/Pi model slugs through explicit aliases in `model_aliases.py`.
4. Use `score` as the 0-100 score.
5. Ignore confidence intervals for now.
6. Use `createdAt` as the source row date.
7. Skip models with no explicit alias or no matching upstream row.

Caveats:

- Rows include harness labels such as Claude Code, Codex, Gemini CLI, and
  Mini-SWE-Agent. Treat these as benchmark execution settings, not as separate
  router model IDs.
- Do not map true model variants that are not exposed by the router catalog. For
  example, `GPT 5.4` is not mapped to `gpt-5.4-mini` or `gpt-5.4-nano`.
