# AGENTS.md

This is the Dari monorepo root. `CLAUDE.md` is a symlink to this file so all coding agents read the same instructions.

## Repository architecture

Top-level projects are intentionally side-by-side. Each has its own build, tooling, and ownership boundary:

- `dari-backend/` — private control plane and hosted-agent runtime backend. Contains the FastAPI API, TypeScript Flue worker, shared Python `libs/*`, and Terraform. Read `dari-backend/AGENTS.md` before touching anything under this path.
- `dari-frontend/` — Vite/React frontend for the authenticated Dari app. It is served in local Compose behind the Vite dev server and proxies `/v1` and `/_dev` to the API when `VITE_API_URL` is empty.
- `dari-landing-page/` — standalone Vite/React marketing site for `dari.dev` / `www.dari.dev`. Keep it separate from authenticated app routing.
- `dari-router-core/` — public Apache-2.0 TypeScript package (`@dari/router-core`) holding the create-your-router framework and deterministic routing policy. Mirrored to `mupt-ai/dari-router-core` on GitHub release publish and published to npm as `@dari/router-core`. It includes a first-party Pi AI execution path with injected credentials so supported models run end to end; custom executors remain overrides rather than a prerequisite. Keep env lookup, DB access, billing, telemetry, secrets, and private control-plane details out. It is consumed as a `file:` dependency (compiled `dist/`) by `dari-routing-backend` and `llm-router-lab`, so build it (`bun run build`) before their checks.
- `dari-routing-backend/` — Bun TypeScript routing runtime. Executes `@dari/router-core` for routing decisions and owns everything hosted around it (auth, resolution, provider execution, billing, telemetry). Read `dari-routing-backend/AGENTS.md` before touching anything under this path.
- `llm-router-lab/` — private router data collection, evaluation, and training experiments. It may depend on production routing code for parity, but production services must not depend on the lab. Keep generated runs, datasets, checkpoints, and credentials untracked. Read `llm-router-lab/AGENTS.md` before touching anything under this path.
- `dari-cli/` — public Go CLI (`module github.com/mupt-ai/dari-cli`). Mirrored to `mupt-ai/dari-cli` when a GitHub release is published via `.github/workflows/mirror-public.yml`.
- `dari-dev-examples/` — public runnable agent bundles. Mirrored to `mupt-ai/dari-dev-examples` on GitHub release publish.
- `dari-skill/` — public AI-coding-tool skill for deploying Dari agents. Mirrored to `mupt-ai/dari-skill` on GitHub release publish.
- `dari-docs/` — Mintlify public router/platform docs at `https://docs.dari.dev`. Entry point is `dari-docs/docs.json`.
- `compose.yml` — root local-development stack: postgres, db-migrate, API, routing backend, optional Flue worker, web, and landing page.

The public `dari` CLI is the one in `dari-cli/`. Do not make `dari-backend/` services, images, tests, or local workflows depend on a sibling CLI checkout except for explicit end-to-end validation commands.

## Frontend copy

- Use Title Case for all frontend UI labels: headings, section titles, buttons, tabs, badges, field/metadata labels, and short enum-like values (e.g. `Zero Data Retention`, `Selector Error`, `Load More`). Full-sentence helper text and descriptions stay in sentence case.
- Capitalize eval group labels as `Your Evals` and `Public Evals` anywhere they appear in frontend UI.

## Frontend tables and segmented controls

- When a table column has a meaningful sort order, make its header a keyboard-accessible sort button with dual up/down chevrons. Set `aria-sort`, describe the next direction in the button label, and highlight only the active chevron direction with the brand color. Leave non-sortable columns as plain headers.
- Metric and mode segmented controls use a subtle outer border and one-pixel dividers between adjacent options. Keep the selected segment visually distinct using the existing foreground/background treatment rather than introducing another control style.

## Public benchmark evals

- Model-label-to-Dari-slug mappings are deploy-versioned JSON in each source's `model-mappings.json` file (see `dari-backend/libs/application/src/agent_host/application/public_benchmark_evals/benchmarks/README.md`). Update mappings through code review, not database or admin UI state.
- Map upstream model names to Dari/Pi slugs with specificity. Treat similarly named models as distinct unless the source clearly identifies them as the same model; for example, `gpt-5.4`, `gpt-5.4-mini`, and `gpt-5.4-nano` are different models. If an upstream label is ambiguous but could reasonably map to more than one exposed model, verify with source docs or web search before adding the alias.
- Treat benchmark rows that differ only by inference setting as the same model family, and map each upstream label to its exact reasoning effort. For example, if the router model is `opus-4.6` and the source lists `opus-4.6 (max)` and `opus-4.6 (high)`, both aliases use the same Dari model slug but produce distinct reasoning-level score rows. Within one benchmark scope, map at most one upstream label to each Dari model slug and reasoning level. This is different from model variants like `gpt-5.4-mini` and `gpt-5.4-nano`, which must stay distinct.
- When the source lists dated rows for the same model family, choose the latest release. If the source lists both dated rows and a dateless official-release row for the same model, prefer the dateless official-release row.
- When extracting benchmark scores, explicitly verify whether higher or lower is better and which raw field is the score. Check source labels/docs when available, then encode the benchmark's `higher_is_better`, metric, units, and score field accordingly in tests and config.
- Treat `fireworks/<model-slug>` as the same model performance as the underlying Fireworks-hosted model when the upstream label clearly names that same model. For current router slugs, `fireworks/deepseek-ai/DeepSeek-V4-Pro` may map to upstream `deepseek-v4-pro` rows when the benchmark source omits provider prefixes.

## Public mirror caveat

Anything committed under `dari-cli/`, `dari-dev-examples/`, `dari-skill/`, or `dari-router-core/` becomes public immediately through subtree mirrors. Do not put secrets, internal-only docs, or private `dari-backend/` implementation details in those paths. Mirror history is rewritten on each push, so external forks/PRs against the mirrors are not durable.

## Common commands

Run commands from the relevant subproject unless shown otherwise.

```bash
# Python services / Agent Host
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

# Router core (build first: routing backend and router lab consume its dist/)
(cd dari-router-core && bun install --frozen-lockfile && bun run typecheck && bun test && bun run build)

# Routing backend
(cd dari-routing-backend && bun install --frozen-lockfile && bun run typecheck && bun test)

# Router lab (needs router core built and routing backend deps installed, per above)
(cd llm-router-lab && bun install --frozen-lockfile && bun run typecheck && bun run test:coverage && bun run build)

# Docs
(cd dari-docs && npm install && npx mint dev)
```

## Local Compose

Use the root `compose.yml` from the monorepo root. When asked to start the frontend/web app, use Docker Compose instead of running Vite/Bun directly from `dari-frontend/`. Include the routing backend when the UI needs router endpoints, and set `VITE_ROUTING_URL` to the browser-facing routing URL (for example, with `ROUTING_HOST_PORT=<port>` and `VITE_ROUTING_URL=http://mac-mini.tailf3cee5.ts.net:<port>`).

```bash
docker compose up -d --build postgres db-migrate api web routing
```

Ports default to Docker-assigned localhost ports so multiple worktrees can run in parallel. Discover them with:

```bash
docker compose port api 8080
docker compose port web 5173
docker compose port routing 8080
```

## Local example deploy/run validation

To validate that an example in `dari-dev-examples/` deploys and runs against the local stack, use the public CLI in `dari-cli/`. This should be an end-to-end exercise only: do not write or modify code to make the example run. If it cannot be completed with documented CLI/API flows, stop and report the gap.

1. Start Compose from the monorepo root. Include the workers when you will run a session, not just publish:

   ```bash
   docker compose up -d --build postgres db-migrate api routing flue-worker
   ```

   The Flue worker owns hosted-agent session execution. Keep this service separate from `routing`, which handles router chat-completions traffic.

2. Get the local API URL/port and point the CLI at it:

   ```bash
   export DARI_API_URL="http://localhost:$(docker compose port api 8080 | awk -F: '{print $2}')"
   ```

3. Log in with the CLI from `dari-cli/`. When a user asks you to deploy/create a local mock agent and Compose is already running, run this command yourself and have the user complete the browser sign-in instead of telling them to run it:

   ```bash
   (cd dari-cli && go run ./cmd/dari auth login --api-url "$DARI_API_URL")
   ```

4. Store required runtime credentials for the current org. The Flue example needs OpenRouter:

   ```bash
   (cd dari-cli && go run ./cmd/dari credentials add OPENROUTER_API_KEY --api-url "$DARI_API_URL")
   ```

5. Deploy an example and then run it via sessions:

   ```bash
   (cd dari-cli && go run ./cmd/dari deploy ../dari-dev-examples/flue-project --api-url "$DARI_API_URL")
   (cd dari-cli && go run ./cmd/dari session create --agent <agent_id> --api-url "$DARI_API_URL")
   (cd dari-cli && go run ./cmd/dari session send <session_id> 'hello from local e2e' --api-url "$DARI_API_URL")
   (cd dari-cli && go run ./cmd/dari session events <session_id> --api-url "$DARI_API_URL" --limit 50)
   ```

## Pre-commit and CI

- The root `.pre-commit-config.yaml` only delegates changed `dari-backend/` files to `dari-backend`'s pre-commit config.
- Install hooks once at the repo root. Do not additionally install hooks inside `dari-backend/`.
- Do not add sibling hooks for `dari-cli/` or public examples unless explicitly requested.

Root CI lives in `.github/workflows/`:

- `pr-checks.yml` runs `dari-backend/scripts/run_predeploy_checks.sh`, Go CLI vet/test/build, routing backend and router lab checks, and Terraform fmt/plan when Terraform or workflow files changed.
- `deploy-dev.yml`, `deploy-prod.yml`, and `deploy-reusable.yml` deploy the private stack. Keep `dari-backend/...` path prefixes intact.
- `mirror-public.yml` publishes the public subtrees.
- `bootstrap.yml` is the one-time GCP bootstrap helper.

When moving paths referenced by CI, grep `.github/workflows/` and update every hit.

## Working rules

- Do not revert unrelated user changes.
- Keep public and private boundaries clear.
- Keep built-in router model capability and estimator metadata in `dari-backend/config/router-model-catalog.json`. Do not duplicate or backfill that catalog-owned metadata into router rows; persist only genuinely per-router choices or runtime state.
- Do not leave one-line pass-through wrappers, alias functions, compatibility shims, dead imports, or other refactor remnants in production code unless there is a concrete compatibility requirement. If a user points out a simplification or asks to inline/remove something, remove the surrounding remnants too and check for the same pattern nearby instead of only fixing the exact line called out.
- Avoid no-op/default implementations in regular application wiring. If a dependency is required for real behavior (email delivery, billing, auth, credentials, external APIs), make missing configuration fail explicitly rather than silently succeeding with a `Noop*`, `Disabled*`, or fake implementation. Use test fakes only inside tests, and keep local-dev shortcuts explicit at the boundary.
- Prefer documented, reproducible commands over ad-hoc scripts.
- Keep the router lab dependency one-way: experiments may reuse `dari-routing-backend` behavior, but runtime or deployment code must not import from `llm-router-lab`.
- When evaluating router capabilities, inspect both `dari-router-core` and the managed `dari-routing-backend`; state explicitly whether support belongs to `createRouter`, the lower-level phased API, or the managed platform.
- For changes crossing service boundaries, validate with root Compose when practical.
- For Terraform, use the Terraform skill/instructions and keep infrastructure changes in Terraform rather than console-only drift.
