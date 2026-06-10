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
