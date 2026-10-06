# Public Benchmark Evals

Each subdirectory owns one public benchmark source: source URL, extraction
rules, and caveats. Keep fixed benchmark IDs and eval metadata in
`registry.py`.

Model slug mappings are deploy-versioned in one `model-mappings.json` file per
source directory. `model_mappings.py` loads and validates every file. A
`source_wide` mapping applies to every benchmark of its source (the Artificial
Analysis pattern); an `eval_scoped` mapping applies only to one fixed benchmark
ID (the Scale pattern — the same model is labeled differently per Scale
leaderboard). Each model maps reasoning level to the exact upstream label for
that row. Eval-scoped values override source-wide values for the same model and
reasoning level. Vals uses `source_reported` aliases because each benchmark row
publishes its own `reasoning_effort` or `compute_effort`; its extractor skips a
row when that exact setting is absent instead of emitting a setting-agnostic
score. A Vals model may also have static mappings for reviewed harness rows or
metadata corrections. Distinct labels are both extracted; when a static and
source-reported alias name the same row, the static level takes precedence.

Mappings must reference a built-in model in
`dari-backend/config/router-model-catalog.json`. The loader also rejects unknown
eval IDs, reasoning levels unsupported by the mapped catalog model, blank
labels, and normalized label collisions within overlapping scopes.

Public benchmarks are synced into the normal `evals` and `eval_scores` tables as
global `dari_curated` eval scorecards. Router create/update only stores selected
`eval_ids`; it does not fetch upstream benchmark data.

Run the sync from `dari-backend` after migrations, or trigger it via
`POST /v1/admin/public-benchmarks/sync`:

```bash
uv run python scripts/sync_public_benchmark_evals.py --strict
```

The sync is idempotent. Published per-task costs (USD) are stored in each
score's `metadata_json.cost_per_task_usd` with `cost_per_task_estimated=false`.
For a missing cost, the sync estimates only when the same source has another
benchmark with a published cost for that exact model and thinking level, and
both benchmarks publish positive costs for at least two other shared
model/level rows. The median shared-cost ratio scales the model's reference
cost; the median of eligible references is stored with
`cost_per_task_estimated=true`. Estimates never serve as anchors. Benchmarks
without that evidence (including Scale and DesignArena today) remain unpriced;
we do not substitute token pricing or costs from different harnesses/sources.
A subsequent sync replaces stale estimates when the upstream values change.

Scores that are no longer found upstream are marked
inactive in `metadata_json` and are excluded from normal eval detail and router
selection. Each sync result also reports upstream labels that no alias claimed
(`unmapped_labels`) — use these to find the exact upstream label when mapping a
newly released model, instead of reading page source.

Production deploys run the strict sync job automatically when benchmark code
changes. To rerun the deployed production job without publishing another
release, use the `Sync Prod Public Evals` GitHub Actions workflow. Strict mode
fails when a fetched source cannot be extracted or mapped. A source that stays
unreachable after retries (for example, an upstream 403) is skipped with
`fetch_failed` and keeps its last synced scores, so one unavailable site does
not block every other benchmark.

Benchmark availability is controlled by the code config:

- Present with `enabled=True`: upsert the global eval, clear `deleted_at`, fetch
  upstream, and upsert emitted model scores as active.
- Present with `enabled=False`: soft-delete the global eval and do not fetch
  upstream.
- Removed from `PUBLIC_BENCHMARK_EVALS`: soft-delete any existing global
  Dari-curated public benchmark eval row.

Model score availability is controlled by the source mapping JSON for enabled
benchmarks:

- A mapped model found upstream is inserted or updated as active.
- Removing a mapping (or an upstream row disappearing) marks the score
  inactive on the next sync, not deleted.
- Re-adding the mapping and finding the upstream row again updates the same
  score back to active.

## Mapping Rules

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
   `registry.py`. Add the source's JSON path to `PUBLIC_BENCHMARK_MAPPING_PATHS`.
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
7. Add reviewed mappings to the source's `model-mappings.json` (under
   `eval_scoped` when labels differ across the source's leaderboards). Run the
   targeted public benchmark tests and a sync. Confirm the synced row counts
   and that no stale score rows remain active for removed mappings.
