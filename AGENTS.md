# AGENTS.md

This is the Dari monorepo root. `CLAUDE.md` is a symlink to this file so all coding agents read the same instructions.

## Repository architecture

Top-level projects are intentionally side-by-side. Each has its own build, tooling, and ownership boundary:

- `dari-backend/` — private control plane backend for managed routers, credentials, evals, and routing activity. Contains the FastAPI API, shared Python `libs/*`, and Terraform. Read `dari-backend/AGENTS.md` before touching anything under this path.
- `dari-frontend/` — Vite/React frontend for the authenticated Dari app. It is served in local Compose behind the Vite dev server and proxies `/v1` and `/_dev` to the API when `VITE_API_URL` is empty.
- `dari-landing-page/` — standalone Vite/React marketing site for `dari.dev` / `www.dari.dev`. Keep it separate from authenticated app routing.
- `dari-business-landing-page/` — standalone Vite/React marketing site for `usedari.com` / `www.usedari.com`, aimed at business and enterprise decision-makers. Keep it separate from the developer landing page and authenticated app routing.
- `dari-router/` — public Apache-2.0 TypeScript package (`@mupt-ai/dari-router`) holding the create-your-router framework, deterministic routing policy, and managed-router YAML examples under `examples/managed/`. Mirrored to `mupt-ai/dari-router` on GitHub release publish and published to npm as `@mupt-ai/dari-router`. It includes a first-party Pi AI execution path with injected credentials so supported models run end to end; custom executors remain overrides rather than a prerequisite. Keep env lookup, DB access, billing, telemetry, secrets, and private control-plane details out. It is consumed as a `file:` dependency (compiled `dist/`) by `dari-routing-backend` and `dari-training`, so build it (`bun run build`) before their checks.
- `dari-routing-backend/` — Bun TypeScript routing runtime. Executes `@mupt-ai/dari-router` for routing decisions and owns everything hosted around it (auth, resolution, provider execution, billing, telemetry). Read `dari-routing-backend/AGENTS.md` before touching anything under this path.
- `dari-training/` — private router data collection, evaluation, and training experiments. It may depend on production routing code for parity, but production services must not depend on training code. Keep generated runs, datasets, checkpoints, and credentials untracked. Read `dari-training/AGENTS.md` before touching anything under this path.
- `dari-cli/` — public Go CLI (`module github.com/mupt-ai/dari-cli`) with managed-router instructions exposed to coding agents through `dari --skill`. Mirrored to `mupt-ai/dari-cli` when a GitHub release is published via `.github/workflows/mirror-public.yml`.
- `dari-docs/` — Mintlify public router/platform docs at `https://docs.dari.dev`. Entry point is `dari-docs/docs.json`.
- `compose.yml` — root local-development stack for the control plane, routing backend, web, and landing page.

The public `dari` CLI is the one in `dari-cli/`. Do not make `dari-backend/` services, images, tests, or local workflows depend on a sibling CLI checkout except for explicit end-to-end validation commands.

## Frontend copy

- Use Title Case for all frontend UI labels: headings, section titles, buttons, tabs, badges, field/metadata labels, and short enum-like values (e.g. `Zero Data Retention`, `Selector Error`, `Load More`). Full-sentence helper text and descriptions stay in sentence case.
- Capitalize eval group labels as `Your Evals` and `Public Evals` anywhere they appear in frontend UI.

## Frontend tables and segmented controls

- When a table column has a meaningful sort order, make its header a keyboard-accessible sort button with dual up/down chevrons. Set `aria-sort`, describe the next direction in the button label, and highlight only the active chevron direction with the brand color. Leave non-sortable columns as plain headers.
- Metric and mode segmented controls use a subtle outer border and one-pixel dividers between adjacent options. Keep the selected segment visually distinct using the existing foreground/background treatment rather than introducing another control style.

## Public benchmark evals

- Model-label-to-Dari-slug mappings are versioned JSON in each benchmark source's `model-mappings.json` file. Update mappings through code review, not database or admin UI state.
- Map upstream model names to Dari/Pi slugs with specificity. Treat similarly named models as distinct unless the source clearly identifies them as the same model; for example, `gpt-5.4`, `gpt-5.4-mini`, and `gpt-5.4-nano` are different models. If an upstream label is ambiguous but could reasonably map to more than one exposed model, verify with source docs or web search before adding the alias.
- Treat benchmark rows that differ only by inference setting as the same model family, and map each upstream label to its exact reasoning effort. For example, if the router model is `opus-4.6` and the source lists `opus-4.6 (max)` and `opus-4.6 (high)`, both aliases use the same Dari model slug but produce distinct reasoning-level score rows. Within one benchmark scope, map at most one upstream label to each Dari model slug and reasoning level. This is different from model variants like `gpt-5.4-mini` and `gpt-5.4-nano`, which must stay distinct.
- When the source lists dated rows for the same model family, choose the latest release. If the source lists both dated rows and a dateless official-release row for the same model, prefer the dateless official-release row.
- When extracting benchmark scores, explicitly verify whether higher or lower is better and which raw field is the score. Check source labels/docs when available, then encode the benchmark's `higher_is_better`, metric, units, and score field accordingly in tests and config.
- Treat `fireworks/<model-slug>` as the same model performance as the underlying Fireworks-hosted model when the upstream label clearly names that same model. For current router slugs, `fireworks/deepseek-ai/DeepSeek-V4-Pro` may map to upstream `deepseek-v4-pro` rows when the benchmark source omits provider prefixes.

## Public mirror caveat

Anything committed under `dari-cli/` or `dari-router/` becomes public immediately through subtree mirrors. Do not put secrets, internal-only docs, or private `dari-backend/` implementation details in those paths. Mirror history is rewritten on each push, so external forks/PRs against the mirrors are not durable.

## Common commands

Run commands from the relevant subproject unless shown otherwise.

```bash
# Python services / Dari backend
(cd dari-backend && uv sync --group dev --frozen && uv run pytest tests)
(cd dari-backend && bash scripts/run_predeploy_checks.sh)

# Go CLI — mirrors CI
(cd dari-cli && go vet ./... && go test -race ./... && go build ./...)

# Web frontend
(cd dari-frontend && bun install --frozen-lockfile && bun run typecheck && bun run test && bun run build)

# Web browser smoke tests (isolated Compose + Playwright)
(cd dari-frontend && bun install --frozen-lockfile && bunx playwright install chromium && bun run test:browser)

# Landing page
(cd dari-landing-page && bun install && bun run build)

# Business landing page
(cd dari-business-landing-page && bun install --frozen-lockfile && bun run typecheck && bun run build)

# Router core (build first: routing backend and dari-training consume its dist/)
(cd dari-router && bun install --frozen-lockfile && bun run typecheck && bun test && bun run build)

# Routing backend
(cd dari-routing-backend && bun install --frozen-lockfile && bun run typecheck && bun test)

# Dari training (needs router core built and routing backend deps installed, per above)
(cd dari-training && bun install --frozen-lockfile && bun run typecheck && bun run test:coverage && bun run build)

# Docs
(cd dari-docs && npm install && npx mint dev)
```

## Local Compose

Use the root `compose.yml` from the monorepo root. When asked to start the frontend/web app, use Docker Compose instead of running Vite/Bun directly from `dari-frontend/`. Include the routing backend when the UI needs router endpoints. When `VITE_ROUTING_URL` is unset, the frontend uses its same-origin `/_routing` Vite proxy to reach the Compose routing service while preserving random host ports; set `VITE_ROUTING_URL` only when the browser needs a different routing origin.

```bash
docker compose up -d --build postgres db-migrate api web routing
```

Ports default to Docker-assigned localhost ports so multiple worktrees can run in parallel. Discover them with:

```bash
docker compose port api 8080
docker compose port web 5173
docker compose port routing 8080
```

Public benchmark evals are not fetched during normal startup. Sync them into
local Postgres explicitly when needed:

```bash
docker compose --profile public-evals run --rm public-evals
```

## Local managed-router example validation

Validate managed-router manifests in `dari-router/examples/managed/` using the public CLI. Keep them distinct from the TypeScript framework examples directly under `dari-router/examples/`.

1. Start the local control plane and routing service from the monorepo root:

   ```bash
   docker compose up -d --build postgres db-migrate api routing
   ```

2. Get the local API URL and authenticate the CLI:

   ```bash
   export DARI_API_URL="http://localhost:$(docker compose port api 8080 | awk -F: '{print $2}')"
   (cd dari-cli && go run ./cmd/dari auth login --api-url "$DARI_API_URL")
   ```

3. Inspect the model catalog and create a manifest example:

   ```bash
   (cd dari-cli && go run ./cmd/dari router models --api-url "$DARI_API_URL")
   (cd dari-cli && go run ./cmd/dari router create ../dari-router/examples/managed/slm-router/router.yml --api-url "$DARI_API_URL")
   ```

The CLI strictly parses and validates the YAML before sending the create request. Router creation has no dry-run flag; use a test organization/router when validating changes. Send traffic only after configuring the local routing backend's required selector and provider credentials.

## Pre-commit and CI

- The root `.pre-commit-config.yaml` only delegates changed `dari-backend/` files to `dari-backend`'s pre-commit config.
- Install hooks once at the repo root. Do not additionally install hooks inside `dari-backend/`.
- Do not add sibling hooks for `dari-cli/` or public examples unless explicitly requested.

Root CI lives in `.github/workflows/`:

- `pr-checks.yml` runs `dari-backend/scripts/run_predeploy_checks.sh`, Go CLI vet/test/build, routing backend and dari-training checks, and Terraform fmt/plan when Terraform or workflow files changed.
- `deploy-dev.yml`, `deploy-prod.yml`, and `deploy-reusable.yml` deploy the private stack. Keep `dari-backend/...` path prefixes intact.
- `mirror-public.yml` publishes the public subtrees.
- `bootstrap.yml` is the one-time GCP bootstrap helper.

When moving paths referenced by CI, grep `.github/workflows/` and update every hit.

## Working rules

- Do not revert unrelated user changes.
- Keep public and private boundaries clear.
- Keep canonical built-in router model identity and estimator metadata in `dari-backend/config/router-model-catalog.json`, and provider-specific capability and execution metadata in `dari-backend/config/provider-model-mappings.json`. Do not duplicate or backfill config-owned metadata into router rows; persist only genuinely per-router choices or runtime state.
- Canonical built-in model IDs use the model owner's namespace, not an execution provider. For example, store `deepseek-ai/DeepSeek-V4-Flash-0731`, then represent Fireworks or OpenRouter through provider mappings and native model IDs.
- Do not leave one-line pass-through wrappers, alias functions, compatibility shims, dead imports, or other refactor remnants in production code unless there is a concrete compatibility requirement. If a user points out a simplification or asks to inline/remove something, remove the surrounding remnants too and check for the same pattern nearby instead of only fixing the exact line called out.
- Avoid no-op/default implementations in regular application wiring. If a dependency is required for real behavior (email delivery, billing, auth, credentials, external APIs), make missing configuration fail explicitly rather than silently succeeding with a `Noop*`, `Disabled*`, or fake implementation. Use test fakes only inside tests, and keep local-dev shortcuts explicit at the boundary.
- Prefer documented, reproducible commands over ad-hoc scripts.
- Keep the training dependency one-way: experiments may reuse `dari-routing-backend` behavior, but runtime or deployment code must not import from `dari-training`.
- When evaluating router capabilities, inspect both `dari-router` and the managed `dari-routing-backend`; state explicitly whether support belongs to `createRouter`, the lower-level phased API, or the managed platform.
- For changes crossing service boundaries, validate with root Compose when practical.
- For Terraform, use the Terraform skill/instructions and keep infrastructure changes in Terraform rather than console-only drift.
