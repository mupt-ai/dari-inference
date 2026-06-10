# SWE-Bench Pro Public

Current public benchmark ID:

`evl_public_swe_bench_pro_public`

User-facing display name:

`SWE-Bench Pro Public`

Source:

`https://labs.scale.com/leaderboard/swe_bench_pro_public`

Extraction:

1. Fetch the Scale Labs leaderboard HTML.
2. Decode the embedded Next.js `entries` payload.
3. Match Dari/Pi model slugs through explicit aliases in `model_aliases.py`.
4. Use `score` as the 0-100 resolve rate.
5. Ignore confidence intervals for now.
6. Use `createdAt` as the source row date.
7. Skip models with no explicit alias or no matching upstream row.

Caveats:

- This source reports SWE-Bench Pro public-set resolve rates, not SWE-bench
  Verified scores.
- The Scale table includes confidence intervals. The sync intentionally ignores
  them until eval scores support uncertainty.
- Do not alias near-family rows unless the mapping is intentionally reviewed.
  For example, `gpt-5.4` should not be mapped to `gpt-5.4-mini` or
  `gpt-5.4-nano`.
- Scale marks some rows with `*` for mini-SWE-agent harness. Other rows may come
  from the broader Scale SWE-Bench Pro leaderboard setup, so treat this
  scorecard as Scale's public leaderboard rather than one uniform harness.
