# Public Benchmark Evals

Each subdirectory owns one public benchmark source: source URL, extraction
rules, and caveats. Keep fixed benchmark IDs and eval metadata in
`registry.py`.

Model slug aliases are admin-managed database state in the
`public_benchmark_model_aliases` table, edited through the
`/v1/admin/public-benchmarks/aliases` endpoints. An alias row with a NULL
`eval_id` applies to every benchmark of its source (the Artificial Analysis
and Vals AI pattern); a row with an `eval_id` applies to that benchmark only
(the Scale pattern — the same model is labeled differently per Scale
leaderboard, and SWE-Bench Pro Private is deliberately unmapped). Alias
`thinking_level` records the reasoning effort used by that exact upstream row.
Within one source/eval scope, each Dari model slug may have at most one alias
for a given reasoning level. Eval-scoped aliases override source-wide aliases
for the same model and reasoning level.

Public benchmarks are synced into the normal `evals` and `eval_scores` tables as
global `dari_curated` eval scorecards. Router create/update only stores selected
`eval_ids`; it does not fetch upstream benchmark data.

Run the sync from `dari-backend` after migrations, or trigger it via
`POST /v1/admin/public-benchmarks/sync`:

```bash
uv run python scripts/sync_public_benchmark_evals.py --strict
```

The sync is idempotent. Scores that are no longer found upstream are marked
inactive in `metadata_json` and are excluded from normal eval detail and router
selection. Each sync result also reports upstream labels that no alias claimed
(`unmapped_labels`) — use these to find the exact upstream label when mapping a
newly released model, instead of reading page source.

Benchmark availability is controlled by the code config:

- Present with `enabled=True`: upsert the global eval, clear `deleted_at`, fetch
  upstream, and upsert emitted model scores as active.
- Present with `enabled=False`: soft-delete the global eval and do not fetch
  upstream.
- Removed from `PUBLIC_BENCHMARK_EVALS`: soft-delete any existing global
  Dari-curated public benchmark eval row.

Model score availability is controlled by alias rows for enabled benchmarks:

- A mapped model found upstream is inserted or updated as active.
- Deleting an alias row (or an upstream row disappearing) marks the score
  inactive on the next sync, not deleted.
- Re-adding the alias and finding the upstream row again updates the same
  score back to active.

## Mapping rules for admin alias edits

- Treat model variants (`mini`, `nano`, `pro`) as distinct models; never fold
  them into the base model's mapping.
- Treat rows that differ only by inference setting (`high`, `medium`,
  `non-reasoning`) as the same model: map them under one slug, record each
  row's exact `thinking_level`, and sync one score row per reasoning level.
- Prefer dateless official-release rows over dated snapshot rows.
- Map only upstream labels that clearly correspond to exposed Dari model
  slugs; when ambiguous, verify with source docs before mapping.

## Adding a Benchmark Source

1. Create `benchmarks/<source_id>/` with extractor code and a `README.md`.
2. Add the fixed public eval ID, display metadata, metric, unit, score range,
   `higher_is_better`, `source_id`, source URL, and extractor wiring in
   `registry.py`. Add the source ID to `PUBLIC_BENCHMARK_SOURCE_IDS`.
3. Extractors take the alias mapping as a parameter and return a
   `PublicBenchmarkExtraction` (mapped results plus unmapped upstream labels);
   they must not embed alias data.
4. Verify the upstream score direction and raw score field. Encode that decision
   in config and tests; do not assume leaderboard position alone is enough.
5. In the source README, document the upstream URL, extraction rule, score
   semantics, harness/settings handling, and any intentionally unmapped rows.
6. Add focused tests in `tests/application/test_public_benchmark_evals.py` that
   cover representative upstream rows, alias selection, score parsing, and
   conservative non-mapping cases.
7. Create alias rows via the admin API (per-benchmark scope if labels differ
   across the source's leaderboards). Run the targeted public benchmark tests
   and a sync. Confirm the synced row counts and that no stale score rows
   remain active for removed mappings.
