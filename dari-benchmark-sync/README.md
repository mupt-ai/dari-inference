# Dari Benchmark Sync

Private job that pulls Dari-curated public benchmark leaderboards, maps their
upstream labels to Dari model slugs, and writes the scorecards into the shared
Postgres database. The API only reads the rows this job writes.

Run it against a database (the `DATABASE_*` variables the API uses):

```bash
uv run python -m dari_benchmark_sync            # skip unreachable sources
uv run python -m dari_benchmark_sync --strict   # also fail on unmapped or malformed sources
```

- Sources and their extractors: `src/dari_benchmark_sync/benchmarks/`.
- Reviewed upstream-to-slug mappings: `benchmarks/<source>/model-mappings.json`.
- Tests: `uv run pytest`. Lint: `uv run ruff check src tests`.

The container image is built from the repository root with
`docker build -f dari-benchmark-sync/Dockerfile .`; the Compose `public-evals`
profile and the Cloud Run sync jobs run that image.
