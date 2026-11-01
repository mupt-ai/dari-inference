# AGENTS.md

This is the sole repository-owned `AGENTS.md` for the Dari monorepo. Root `CLAUDE.md` points here.

## Most important rules
- At dari.dev, simplicity is gold. Do not add random, fancy little architectural things. Simple, fast, clean.
- In a feature that has not been pushed to prod, we do not care about backwards compatibility. It is okay to break something that has 0 users.
- Every frontend feature must have an accompanying API/CLI feature and vice-versa.

## Project boundaries

- `dari-backend/` — private FastAPI control plane, shared Python libraries, and Terraform.
- `dari-frontend/` — authenticated Vite/React app.
- `dari-landing-page/` — `dari.dev` developer marketing site.
- `dari-business-landing-page/` — `usedari.com` business marketing site.
- `dari-router/` — public Apache-2.0 TypeScript package, published as `@mupt-ai/dari-router`; owns the router framework and deterministic policy, not credentials, persistence, billing, or telemetry.
- `dari-pareto/` — public Apache-2.0 React package, published as `@mupt-ai/dari-pareto`; renders static and interactive Pareto frontier plots from consumer-supplied data.
- `dari-gateway/` — Apache-2.0 TypeScript package, `@mupt-ai/dari-gateway`; the self-hostable gateway runtime (protocol translation, provider execution, subscription pooling, failover, prefix-cache state) behind one `GatewayPlatform` seam, plus the self-hosted platform in `src/self_host/`. Intended for public release: no secrets, internal documentation, or private control-plane details.
- `dari-routing-backend/` — hosted routing service: `dari-gateway` composed with the hosted platform (control-plane resolution, billing, ingest, Sentry, PostHog), the hosted selector chain, and hosted-only routes.
- `dari-training/` — private data collection and training experiments. It may import production routing behavior; production code must never import training code. Keep generated data, traces, checkpoints, and credentials untracked.
- `dari-cli/` — public Go CLI. Private backend builds, tests, and images must not depend on this sibling checkout except in explicit end-to-end validation.
- `dari-docs/` — Mintlify public documentation.

`dari-cli/`, `dari-router/`, and `dari-pareto/` are mirrored publicly with rewritten history. Never place secrets, internal documentation, or private control-plane details there.

Build `dari-router` before validating `dari-gateway`, `dari-routing-backend`, or `dari-training`. `dari-gateway` pins the published `@mupt-ai/dari-router` so the public mirror installs unchanged; run `scripts/link-gateway-router.sh` after installing `dari-gateway` to test against the local router checkout (CI does this in every job). `dari-routing-backend` consumes the local router and `dari-gateway` through `file:` dependencies. Install `dari-gateway` dependencies and link the router before `dari-routing-backend` or `dari-training`: gateway sources resolve them from `dari-gateway/node_modules`. Build `dari-gateway` before validating `dari-training`: Node resolves it through `dist/`, while Bun uses its sources.

## Subproject hazards

- Generate structural Alembic migrations from SQLAlchemy metadata against an upgraded database; do not hand-write them.
- A migration must be safe with the code version before it and after it: Cloud Run keeps the previous revision serving until the new one is healthy, and the deploy applies migrations before the API rolls. Additive changes ship with their code. Removing, renaming, or tightening anything running code touches ships as expand, code, contract across releases, and the contract migration merges only after the code that stopped depending on the old shape has been released to prod. Merged to `main` is not enough: prod deploys on releases, and a release carrying both is the outage again.
- Run `bash scripts/run_migration_lint.sh` in `dari-backend` before opening any PR that adds a migration; CI runs it too. A finding is a sequencing question, not a comment to add: make the migration additive or split the release, then put `op.execute("-- squawk-ignore <rule>")` only in the contract migration, naming the earlier release. Never in the same PR as the model change.
- When a plan includes a migration that removes, renames, or tightens anything, the plan states the release sequence.
  - A column is in use until it leaves the SQLAlchemy model and the diagnostics views: the ORM selects every mapped column, so "nothing reads it" is not enough.
  - Drop: release 1 removes the mapping and any diagnostics view reference, and loosens the column's NOT NULL unless it has a server default; release 2 drops the column.
  - Rename: release 1 adds the new column nullable, dual-writes, reads new with fallback to old, and backfills; then the old column follows the Drop sequence, with its NOT NULL loosened in the same release its mapping goes. Three releases, never two.
  - NOT NULL: release 1 adds it nullable or with a server default and starts writing it; backfill; release 2 adds the constraint.
  - Anything else, same two questions: what does the revision still serving select or write, and what does the database still require that the new code no longer writes?
- If opening a PR requires a split, say so, open only the first PR with `(1/N)` in its title, and name in its description what each later part does and which release it waits for. Open each later part only once the release carrying the part before it is serving in prod: a stacked PR turns green the moment its base merges and is one click from the outage.
- Keep protocol translation directional in `dari-gateway`: client input in `src/protocol/input`, canonical interactions in `src/interaction`, client output in `src/protocol/output`, and provider translation in `src/providers`.
- `dari-gateway` must not import `dari-routing-backend`; hosted behavior enters only through `GatewayPlatform` and the selector backend.
- Training tests and ordinary validation must not make paid provider or sandbox calls.
- `dari-routing-backend` keeps a copied `dari-router` dependency. After rebuilding the router, refresh it before training validation: `(cd dari-routing-backend && rm -rf node_modules/@mupt-ai/dari-router && bun install)`.

## Frontend conventions

- Use Title Case for headings, controls, badges, metadata labels, and short enum-like values. Keep sentence-style descriptions and helper text in sentence case. Use `Your Evals` and `Public Evals` exactly.
- Sortable table headers must be keyboard-accessible, set `aria-sort`, describe the next direction, show both chevrons, and highlight only the active direction. Non-sortable headers stay plain.
- Segmented controls use the existing bordered, divided treatment; distinguish selection with the existing foreground/background style.

## Public benchmark evals

- Keep model aliases in each source's reviewed `model-mappings.json`, never in database or admin state.
- Map upstream labels to exact Dari model slugs and reasoning levels. Distinct variants remain distinct; inference settings remain separate rows for the same model family. Within a benchmark scope, allow at most one upstream label per Dari slug and reasoning level. Verify ambiguous labels against source documentation.
- Prefer the latest dated release, or a dateless official-release row over dated rows for the same model.
- Verify the source score field and whether higher or lower is better; encode direction, metric, units, and score field in config and tests.
- A provider-prefixed slug may use an upstream row for the same underlying model when the identity is unambiguous.

## Validation

Run commands from the relevant subproject:

```bash
(cd dari-backend && bash scripts/run_predeploy_checks.sh)
(cd dari-cli && go vet ./... && go test -race ./... && go build ./...)
(cd dari-frontend && bun install --frozen-lockfile && bun run typecheck && bun run test && bun run build)
(cd dari-frontend && bunx playwright install chromium && bun run test:browser)
(cd dari-landing-page && bun install --frozen-lockfile && bun run typecheck && bun run build)
(cd dari-business-landing-page && bun install --frozen-lockfile && bun run typecheck && bun run build)
(cd dari-router && bun install --frozen-lockfile && bun run typecheck && bun test && bun run build)
(cd dari-pareto && bun install --frozen-lockfile && bun run typecheck && bun test && bun run test:package)
(cd dari-gateway && bun install --frozen-lockfile && ../scripts/link-gateway-router.sh && bun run typecheck && bun test)
(cd dari-routing-backend && bun install --frozen-lockfile && bun run typecheck && bun test)
(cd dari-training && bun install --frozen-lockfile && bun run typecheck && bun run test:coverage && bun run build)
```

Use root Compose—not a standalone Vite process—for local app work:

```bash
docker compose up -d --build postgres db-migrate api web routing
docker compose port api 8080
docker compose port web 5173
docker compose port routing 8080
```

The frontend uses same-origin proxies when API/routing URLs are unset. Add `routing` when router endpoints are needed. Public eval data is opt-in: `docker compose --profile public-evals run --rm public-evals`.

For managed-router examples, follow `dari-router/examples/managed/README.md`. Router creation has no dry-run; validate against a test organization.

Install pre-commit hooks only at the monorepo root. When moving paths, update every matching reference in `.github/workflows/`.

## Other Rules

- Do not revert unrelated user changes.
- Prefer `??` when `null` or `undefined` means absent; preserve valid falsy values such as `0`.
- Pass semantic identifiers explicitly. Do not derive IDs such as `source_id` from filesystem paths; resolve paths at the loader boundary and pass them in.
- Canonical built-in model identity and estimator metadata live in `dari-backend/config/router-model-catalog.json`; model provider execution metadata lives in `dari-backend/config/provider-model-mappings.json` and gateway (OpenRouter, Vercel AI Gateway) execution metadata in `dari-backend/config/gateway-model-mappings.json`. Canonical IDs use the model owner's namespace, not the execution provider. Do not duplicate config-owned metadata in router rows.
- Remove obsolete wrappers, aliases, compatibility shims, dead imports, and nearby remnants when simplifying code unless compatibility is required.
- Required production dependencies must fail explicitly when unconfigured. No no-op or fake defaults in application wiring; keep fakes in tests and local shortcuts explicit at the boundary.
- When describing router support, inspect both `dari-router` and `dari-routing-backend` and distinguish `createRouter`, the phased API, and the managed platform.
- Validate cross-service changes with root Compose when practical.
