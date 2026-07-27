# AGENTS.md

This is the Agent Host subproject inside the Dari monorepo. `CLAUDE.md` is a symlink to this file so all coding agents read the same instructions.

## Architecture

Agent Host is the private control plane and runtime backend for Dari.

### Product boundaries

Keep hosted-agent/Flue deployment code visibly separate from router and shared
platform code. In the API, hosted-agent routes live under
`services/api/app/routes/v1/agent_runtime/`; router routes stay under
`services/api/app/routes/v1/routing/` and eval routes under `.../evals/`.
Shared auth/org/billing/credentials/admin routes stay at the v1 platform level.

### Services

- `services/api` — FastAPI HTTP control plane.
  - Owns request auth, routing, validation, response shaping, OpenAPI, and SSE/event streaming.
  - Starts or signals long-running work; it must not run agent execution inline.
  - Route modules should stay thin: parse input, call shared application services, translate errors.
- `services/flue-worker` — TypeScript Flue session worker.
  - Claims queued messages, owns leases/retries/session state, and runs Flue projects inside session-owned runtime sandboxes when provider credentials are configured.
  - Mutates state through the database-backed worker APIs, not by calling public HTTP routes.

### Shared libraries

- `libs/application` — use-case layer called by API and workers: publishing, source snapshots, sessions, organizations, credentials.
- `libs/contracts` — wire schemas crossing process/API boundaries: manifest, public HTTP request/response bodies, SSE payloads, and worker payloads.
- `libs/domain` — core entities, IDs, state transitions, and business invariants.
- `libs/db` — SQLAlchemy models, repositories, async engine/session setup, and Alembic migrations. This is the canonical schema.
- `libs/execution` — provider/runtime integration: object stores, credential ciphers, routing/model helpers, and compatibility helpers for stored versions.
- `libs/observability` — telemetry helpers that must not log request bodies, auth headers, bearer tokens, or secrets.

### Flue execution flow

1. Agent source is a normal Flue project with a minimal `dari.yml` (`name` plus optional runtime `sandbox.env`/`sandbox.secrets`).
2. Publishing captures a source snapshot, validates declared credentials, derives server-owned Flue runtime metadata, and persists agent/version records.
3. The TypeScript Flue worker claims queued messages from the database, acquires the session-owned Flue runtime sandbox, checks out the pinned source bundle inside that sandbox, installs/builds the Flue Node target there, starts `dist/server.mjs` in the sandbox, and invokes the named agent through Flue's public `/agents/<name>/<id>` HTTP surface for the bounded turn.
4. The worker injects declared environment variables and resolved secrets into the sandboxed Node server, records events, updates message status, shuts the server down cleanly for SQLite checkpointing, and persists durable Flue state for the next turn.

## Dependency and layering rules

- `services/api` and `services/flue-worker` must call shared code or shared contracts where practical; do not duplicate business logic across services.
- Workers must not call the public HTTP API to mutate internal state.
- Canonical persistence lives in `libs/db`; services must not redeclare database models.
- Provider-specific code belongs in `libs/execution`, not API or worker route/activity glue.
- Reusable public API schemas belong in `libs/contracts`, not inline in `services/api/.../views.py`.
- Generic boundary/coercion helpers (for example non-empty payload fields, diagnostic coercions, decimals, datetimes, UTF-8 truncation, JSON sizing, and safe object-key path parts) belong in `libs/contracts/src/agent_host/contracts/helpers/*`; do not add private copies in feature modules.
- Keep the public API provider-neutral even if the execution layer supports multiple providers.
- The public `dari` CLI lives in sibling `../dari-cli/`; do not make Agent Host builds/tests/images depend on that checkout.

## Package management

- Python uses `uv` only. Never invoke `pip`, `pip install`, or `python -m venv` directly.
- The Python workspace root is this directory. Shared libraries are exposed through the root `pyproject.toml`.
- Each Python service also has its own `.venv`; run `uv sync` inside a service before service-local tests.

## Common commands

```bash
# Install dev deps for this subproject
uv sync --group dev --frozen

# Shared-library tests
uv run pytest tests

# Single test / filter
uv run pytest tests/application/test_publishing.py -k flue -q

# Format + lint
uv run ruff format .
uv run ruff check libs tests

# Full predeploy gate — source of truth for CI
bash scripts/run_predeploy_checks.sh

# Pre-commit gate
uv run pre-commit run --all-files --show-diff-on-failure

# Per-service tests
(cd services/api && uv sync --group dev --frozen && uv run pytest -q)
(cd services/flue-worker && npm ci && npm test)

# Alembic — always autogenerate structural migrations
uv run alembic -c libs/db/alembic.ini revision --autogenerate -m "..."
uv run alembic -c libs/db/alembic.ini upgrade head
```

## Database and migrations

- Before creating any structural Alembic migration, start and upgrade the root Compose database, then run `revision --autogenerate` against that live database; never hand-write the initial migration.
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

- Do not use Python `assert` statements in production code. Use explicit checks that raise clear exceptions instead. `assert` is acceptable in tests.
- Do not revert unrelated user changes.
- Prefer updating docs and infra definitions over undocumented platform changes.
- Define one canonical env var per setting; do not add aliases unless explicitly requested for migration.
- Treat `README.md` as external product description and Linear as internal implementation plan.
- Keep branch history linear; do not create merge commits on feature branches.
- Before reporting merge readiness, run the relevant tests/lint on a branch that can merge cleanly with latest `main`.
- Before opening/updating a PR that touches this subproject, run `bash scripts/run_predeploy_checks.sh` from `dari-backend/` in an environment with required DB env vars, and fix formatter changes.
- When adding a new model to `config/router-model-catalog.json`, inherit `average_output_tokens` from the direct predecessor model unless you have measured data justifying different values. Do not pick arbitrary per-level estimates.

## Current infra defaults

- GCP region: `us-central1`
- GCP projects: `dari-agent-host-dev`, `dari-agent-host-prod`
- Environments: `dev`, `prod`
- Terraform root: `terraform/`
- Session worker pool: `agent-host-session-worker`
- Session idle timeout target: about 30 minutes, aligned with E2B idle windows.
