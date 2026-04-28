# AGENTS.md

This is the Agent Host subproject inside the Dari monorepo. `CLAUDE.md` is a symlink to this file so all coding agents read the same instructions.

## Architecture

Agent Host is the private control plane and runtime backend for Dari.

### Services

- `services/api` — FastAPI HTTP control plane.
  - Owns request auth, routing, validation, response shaping, OpenAPI, and SSE/event streaming.
  - Starts or signals long-running work; it must not run agent execution inline.
  - Route modules should stay thin: parse input, call shared application services, translate errors.
- `services/worker` — Python Temporal session worker.
  - Owns durable session/message orchestration and sandbox-backed activities.
  - Mutates state through shared `libs/application` + `libs/db`, not by calling the API.
- `services/pi-worker` — TypeScript Temporal worker for the deterministic pi kernel.
  - Runs `initializeWorkflowState` / `stepWorkflowState` and returns provider requests or tool-execution requests.
  - Does not execute tools or provider calls directly in Agent Host.

### Shared libraries

- `libs/application` — use-case layer called by API and workers: publishing, source snapshots, sessions, organizations, credentials.
- `libs/contracts` — wire schemas crossing process/API boundaries: manifest, public HTTP request/response bodies, SSE payloads, Temporal activity/workflow payloads.
- `libs/domain` — core entities, IDs, state transitions, and business invariants.
- `libs/db` — SQLAlchemy models, repositories, async engine/session setup, and Alembic migrations. This is the canonical schema.
- `libs/execution` — provider/runtime integration: E2B, local sandboxing, object stores, credential ciphers, prepared runtimes, and pi sandbox-tool execution.
- `libs/observability` — telemetry helpers that must not log request bodies, auth headers, bearer tokens, or secrets.

### Managed pi execution flow

1. Agent source contains `dari.yml` with `harness: pi`, instructions, runtime, sandbox, LLM, and tools.
2. Publishing parses the manifest, captures a source snapshot, prepares runtime metadata, and persists agent/version records.
3. Runtime metadata stores the merged system prompt, built-in/custom tool profile, credentials references, and prepared-runtime handle.
4. The Python session worker drives the durable session workflow through Temporal.
5. The pi-kernel worker advances the deterministic pi state and returns either prepared provider requests or tool execution requests.
6. Python worker activities execute provider calls and sandbox tools. Pi's TypeScript tool definitions provide schemas/descriptions; actual read/bash/edit/write/grep/find/ls behavior in Agent Host lives in `libs/execution/src/agent_host/execution/pi/tool_sandbox_executor.py`.

Keep field names and behavior aligned across the TypeScript schemas and Python executor.

## Dependency and layering rules

- `services/api` and `services/worker` must call shared code in `libs/`; do not duplicate business logic across services.
- Workers must not call the HTTP API to mutate internal state.
- Canonical persistence lives in `libs/db`; services must not redeclare database models.
- Provider-specific code belongs in `libs/execution`, not API or worker route/activity glue.
- Reusable public API schemas belong in `libs/contracts`, not inline in `services/api/.../views.py`.
- Keep the public API provider-neutral even if the execution layer supports multiple providers.
- The public `dari` CLI lives in sibling `../dari-cli/`; do not make Agent Host builds/tests/images depend on that checkout.

## Package management

- Python uses `uv` only. Never invoke `pip`, `pip install`, or `python -m venv` directly.
- The Python workspace root is this directory. Shared libraries are exposed through the root `pyproject.toml`.
- Each Python service also has its own `.venv`; run `uv sync` inside a service before service-local tests.
- `services/pi-worker` uses `bun` for install and npm/tsx for tests. It needs private `@mupt-ai/pi-coding-agent` access via `GITHUB_TOKEN` or local `PI_MONO_PATH` as documented in `services/pi-worker/README.md`.

## Common commands

```bash
# Install dev deps for this subproject
uv sync --group dev --frozen

# Shared-library tests
uv run pytest tests

# Single test / filter
uv run pytest tests/application/test_publishing.py -k built_in_tools -q

# Format + lint
uv run ruff format .
uv run ruff check libs tests

# Full predeploy gate — source of truth for CI
bash scripts/run_predeploy_checks.sh

# Pre-commit gate
uv run pre-commit run --all-files --show-diff-on-failure

# Per-service tests
(cd services/api && uv sync --group dev --frozen && uv run pytest -q)
(cd services/worker && uv sync --group dev --frozen && uv run pytest -q)

# Alembic — always autogenerate structural migrations
uv run alembic -c libs/db/alembic.ini revision --autogenerate -m "..."
uv run alembic -c libs/db/alembic.ini upgrade head

# pi-worker tests, when registry/local pi dependency is available
(cd services/pi-worker && bun install && npm test)
```

## Database and migrations

- Generate migrations with Alembic autogenerate; do not hand-write new migrations from scratch.
- If a generated migration is wrong, fix SQLAlchemy metadata and regenerate.
- Keep migration graph linear. When rebasing onto a newer head, repoint `down_revision` rather than adding a merge revision unless explicitly requested.
- Only make minimal non-structural cleanup to generated migrations.

## Runtime/resource rules

- When adding durable resources later referenced by public ID, persist ownership metadata at creation time.
- Keep user-visible filenames/paths separate from internal storage keys.
- Normalize user-supplied names at ingress.
- Store provider-specific object locations as internal metadata rather than exposing them through the public API.
- For provider-prepared runtimes, `prepared_ref` is the durable Agent Host handle, not necessarily the exact provider launch reference.
  - For E2B, `metadata_json.build_id` identifies the exact prepared build.
  - The execution launch reference is derived by the provider adapter, currently `prepared_ref:build_id`.
  - `metadata_json.template_id` is provider-native diagnostic/cleanup metadata only.

## Session behavior

- Session state is durable in the platform database.
- At most one active execution handles a session while it is in use.
- New messages queue against the active execution when one exists.
- Idle sessions can stop active execution and later resume under the same `session_id`.

## Local end-to-end testing via root Compose

Run Compose from the monorepo root, not from `agent-host/`.

For API/publish-path work:

```bash
TEMPORAL_HOST_PORT=27233 \
TEMPORAL_UI_HOST_PORT=28233 \
API_HOST_PORT=28081 \
docker compose up -d --build postgres temporal db-migrate api
```

For session/pi-worker/runtime work:

```bash
TEMPORAL_HOST_PORT=37233 \
TEMPORAL_UI_HOST_PORT=38233 \
API_HOST_PORT=38081 \
SESSION_WORKER_HEALTH_HOST_PORT=8182 \
docker compose up -d --build postgres temporal db-migrate api session-worker pi-kernel-worker
```

The root compose API sets `ALLOW_TEST_API_KEYS=true`, so any non-JWT bearer token can auto-provision a synthetic org for ad-hoc local testing. Prefer normal public CLI flows when validating user-facing deploy/session behavior:

```bash
export DARI_API_URL=http://localhost:<api-port>
export DARI_API_KEY=<org-api-key-or-test-token>

(cd ../dari-cli && go run ./cmd/dari deploy ../dari-dev-examples/hello-pi --api-url "$DARI_API_URL")
(cd ../dari-cli && go run ./cmd/dari session create --agent <agent_id> --api-url "$DARI_API_URL")
(cd ../dari-cli && go run ./cmd/dari session send <session_id> 'hello from local e2e' --api-url "$DARI_API_URL")
(cd ../dari-cli && go run ./cmd/dari session events <session_id> --api-url "$DARI_API_URL" --limit 50)
```

If Docker chose an automatic API port:

```bash
docker compose port api 8080
```

When piping scripts into the API container, prefer stdin over `docker cp` so the mounted local libraries are used:

```bash
docker compose exec -T api uv run python - < /tmp/your_script.py
```

Inside Compose, Postgres is reachable at `postgres:5432`, not `localhost`. Compose volumes are durable, so use fresh IDs in DB-driving scripts.

## Terraform

- Use Terraform for environment/infrastructure changes: Cloud Run, Cloud SQL, buckets, service accounts/IAM, Artifact Registry, Secret Manager, VPC/networking/connectors, GitHub OIDC/WIF, and related APIs.
- Do not make console-only changes except for emergencies or hard external blockers; reflect unavoidable drift back into Terraform immediately.
- Keep `dev` and `prod` as separate roots. Do not introduce Terraform workspaces.
- Commit `.terraform.lock.hcl`; never commit `.terraform/` directories or state files.
- If new resources require deployer IAM or enabled APIs, update `terraform/bootstrap/dev` and `terraform/bootstrap/prod` in the same change or call out the required bootstrap apply.

Layout:

- `terraform/bootstrap/dev`, `terraform/bootstrap/prod` — state buckets, GitHub OIDC/WIF, Terraform deployer service accounts.
- `terraform/environments/dev`, `terraform/environments/prod` — environment stacks.
- `terraform/modules/*` — reusable modules.

Normal Terraform apply flow is through GitHub Actions. Dev applies on push to `main`; prod applies via manual workflow.

## Working rules

- Do not revert unrelated user changes.
- Prefer updating docs and infra definitions over undocumented platform changes.
- Define one canonical env var per setting; do not add aliases unless explicitly requested for migration.
- Treat `README.md` as external product description and Linear as internal implementation plan.
- Keep branch history linear; do not create merge commits on feature branches.
- Before reporting merge readiness, run the relevant tests/lint on a branch that can merge cleanly with latest `main`.
- Before opening/updating a PR that touches this subproject, run `bash scripts/run_predeploy_checks.sh` from `agent-host/` in an environment with required DB env vars, and fix formatter changes.

## Current infra defaults

- GCP region: `us-central1`
- GCP projects: `dari-agent-host-dev`, `dari-agent-host-prod`
- Environments: `dev`, `prod`
- Terraform root: `terraform/`
- Temporal task queues: `dari-sessions`, `dari-pi-kernel`
- Session idle timeout target: about 30 minutes, aligned with E2B idle windows.
