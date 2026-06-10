# HiL-Bench

Current public benchmark ID:

`evl_public_hil`

User-facing display name:

`HiL-Bench`

Source:

`https://labs.scale.com/leaderboard/hil`

Extraction:

1. Fetch the Scale Labs leaderboard HTML.
2. Decode the embedded Next.js `entries` payload.
3. Match Dari/Pi model slugs through explicit aliases in `model_aliases.py`.
4. Use `score` as the 0-100 score.
5. Ignore confidence intervals for now.
6. Use `createdAt` as the source row date.
7. Skip models with no explicit alias or no matching upstream row.

Caveats:

- Do not map true model variants that are not exposed by the router catalog. For
  example, `GPT-5.4` is not mapped to `gpt-5.4-mini` or `gpt-5.4-nano`.
- Rows such as `Grok-4.20` are not mapped to `grok-4.3` because those are
  different versioned model names.
