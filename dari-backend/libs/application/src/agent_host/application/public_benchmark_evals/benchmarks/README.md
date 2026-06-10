# Public Benchmark Evals

Each subdirectory owns one public benchmark source: source URL, extraction
rules, model slug aliases, and caveats. Keep fixed benchmark IDs and eval
metadata in `registry.py`; keep model slug aliases in the benchmark
subdirectory. Do not store slug mappings in the database.

Public benchmarks are synced into the normal `evals` and `eval_scores` tables as
global `dari_curated` eval scorecards. Router create/update only stores selected
`eval_ids`; it does not fetch upstream benchmark data.

Run the sync from `dari-backend` after migrations:

```bash
uv run python scripts/sync_public_benchmark_evals.py --strict
```

The sync is idempotent. Scores that are no longer found upstream are marked
inactive in `metadata_json` and are excluded from normal eval detail and router
selection.

Benchmark visibility is controlled by the code config:

- Present with `enabled=True`: upsert the global eval, clear `deleted_at`, fetch
  upstream, and upsert emitted model scores as active.
- Present with `enabled=False`: soft-delete the global eval and do not fetch
  upstream.
- Removed from `PUBLIC_BENCHMARK_EVALS`: soft-delete any existing global
  Dari-curated public benchmark eval row.

Model score visibility is controlled by extractor output for enabled benchmarks:

- A mapped model found upstream is inserted or updated as active.
- A previously synced public benchmark score that is no longer emitted is marked
  inactive, not deleted.
- Re-adding the mapping and finding the upstream row again updates the same
  score back to active.

## Adding a Benchmark Source

1. Create `benchmarks/<source_id>/` with source-specific aliases, extractor
   code, and a `README.md`.
2. Add the fixed public eval ID, display metadata, metric, unit, score range,
   `higher_is_better`, source URL, and extractor wiring in `registry.py`.
3. Keep slug mappings in code, not in the database. Map only upstream model
   labels that clearly correspond to exposed Dari/Pi model slugs.
4. Before adding each alias, verify whether similarly named models are true
   model variants or only harness/setting variants. For example, `gpt-5.4-mini`
   is a model variant, while `GPT-5.4 (Mini-SWE)` names a harness.
5. Verify the upstream score direction and raw score field. Encode that decision
   in config and tests; do not assume leaderboard position alone is enough.
6. In the source README, document the upstream URL, extraction rule, score
   semantics, harness/settings handling, and any intentionally unmapped rows.
7. Add focused tests in `tests/application/test_public_benchmark_evals.py` that
   cover representative upstream rows, alias selection, score parsing, and
   conservative non-mapping cases.
8. Run the targeted public benchmark tests and a local sync. Confirm the synced
   row counts and that no stale score rows remain active for removed mappings.
