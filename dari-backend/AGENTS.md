# AGENTS.md

This is the private control plane backend inside the Dari monorepo. `CLAUDE.md` is a symlink to this file so all coding agents read the same instructions.

## Architecture

The Dari backend is the private control plane for the Dari router platform.

### Product boundaries

Router routes live under `services/api/app/routes/v1/routing/` and eval routes
under `.../evals/`. Shared auth/org/billing/credentials/admin routes stay at
the v1 platform level.

### Services

- `services/api` — FastAPI HTTP control plane.
  - Owns request auth, routing, validation, response shaping, and OpenAPI.
  - Route modules should stay thin: parse input, call shared application services, translate errors.

### Shared libraries

- `libs/application` — use-case layer called by the API: routing, routing activity, organizations, credentials, billing, evals, admin.
- `libs/contracts` — wire schemas crossing process/API boundaries: public HTTP request/response bodies.
- `libs/domain` — core entities, IDs, state transitions, and business invariants.
- `libs/db` — SQLAlchemy models, repositories, async engine/session setup, and Alembic migrations. This is the canonical schema.
- `libs/execution` — provider integration: object stores, credential ciphers, managed provider keys, cost tracking.
- `libs/observability` — telemetry helpers that must not log request bodies, auth headers, bearer tokens, or secrets.

## Dependency and layering rules

- Canonical persistence lives in `libs/db`; services must not redeclare database models.
- Provider-specific code belongs in `libs/execution`, not API route glue.
- Reusable public API schemas belong in `libs/contracts`, not inline in `services/api/.../views.py`.
- Generic boundary/coercion helpers (for example non-empty payload fields, diagnostic coercions, decimals, datetimes, UTF-8 truncation, JSON sizing, and safe object-key path parts) belong in `libs/contracts/src/agent_host/contracts/helpers/*`; do not add private copies in feature modules.
- Keep the public API provider-neutral even if the execution layer supports multiple providers.
- The public `dari` CLI lives in sibling `../dari-cli/`; do not make backend builds/tests/images depend on that checkout.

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
uv run pytest tests/application/test_routing.py -q

# Format + lint
uv run ruff format .
uv run ruff check libs tests

# Full predeploy gate — source of truth for CI
bash scripts/run_predeploy_checks.sh

# Pre-commit gate
uv run pre-commit run --all-files --show-diff-on-failure

# Per-service tests
(cd services/api && uv sync --group dev --frozen && uv run pytest -q)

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
- Keep canonical model identity and `average_output_tokens` in `config/router-model-catalog.json`; keep provider-specific execution metadata in `config/provider-model-mappings.json`. Every provider mapping declares `native_model_id` explicitly — nothing derives it from the canonical ID at runtime. When adding a model, inherit `average_output_tokens` from the direct predecessor unless measured data justifies different values. Do not pick arbitrary per-level estimates.

## Current infra defaults

- GCP region: `us-central1`
- GCP projects: `dari-agent-host-dev`, `dari-agent-host-prod`
- Environments: `dev`, `prod`
- Terraform root: `terraform/`
