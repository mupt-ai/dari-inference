# SWE-bench

Current public benchmark ID:

`evl_public_swe_bench_verified`

User-facing display name:

`SWE-bench Verified`

Source:

`https://raw.githubusercontent.com/SWE-bench/swe-bench.github.io/master/data/leaderboards.json`

Extraction:

1. Read the `Verified` leaderboard.
2. Keep rows whose `name` starts with `mini-SWE-agent +`.
3. Match Dari/Pi model slugs through explicit aliases in `model_aliases.py`.
4. If multiple rows match one model, choose the highest `resolved` score, with
   latest `date` as the tie-breaker.
5. Skip models with no explicit alias or no matching upstream row.
6. Upsert rows into the global `evl_public_swe_bench_verified` eval. Existing
   public benchmark rows not found during a later sync are marked inactive.

Caveats:

- These scores compare models inside the mini-SWE-agent scaffold, not raw model
  capability across every agent system.
- Several current router models only have near-family upstream rows or no row;
  do not add aliases unless the mapping is intentionally reviewed.
- Do not mix OpenHands, Sonar, Refact, SWE-agent, or other harness rows into this
  benchmark ID. Those measure different full agent systems.
- The current extraction intentionally uses the broader `mini-SWE-agent +`
  harness rows for coverage. Revisit this if the leaderboard publishes broader
  mini-SWE-agent v2 coverage for the router model set.
