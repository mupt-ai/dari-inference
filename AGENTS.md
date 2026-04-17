# AGENTS.md

This repository is the planning and implementation home for Agent Host.

## Repo Context

- Product name: `Agent Host`
- CLI name: `dari` (maintained in a separate public repo)
- Primary deploy model: CLI-first source deploys
- Current infra target: Google Cloud
- Environments: `dev` and `prod`
- Terraform root: `terraform/`

## Code Layout

- `services/api`
  - the HTTP control-plane service
  - owns request auth, routing, validation, API responses, and SSE streaming
  - should start or signal background execution, not implement long-running execution inline
- `services/worker`
  - the background execution service
  - owns Temporal workflows and activities
  - should run session/message orchestration and sandbox-backed execution

- `libs/application`
  - shared use-case layer called by both `api` and `worker`
  - examples: create agent, publish version, create session, enqueue message, complete message
- `libs/domain`
  - core business rules and entities
  - examples: agents, versions, sessions, messages, files, and their allowed state transitions
- `libs/db`
  - shared persistence layer
  - owns database models, repositories, queries, engine/session setup, and Alembic migrations
- `libs/contracts`
  - schemas and payload shapes that cross boundaries
  - examples: API request/response shapes, SSE event payloads, manifest schema, workflow/activity payloads
  - reusable public HTTP transport schemas belong here, not inline in API route modules
- `libs/execution`
  - runtime and integration layer for actually running work
  - owns E2B integration, Python/TypeScript runtime bootstrap, SDK adapters, and bucket-backed workspace mount logic

## Dependency Rules

- `services/api` and `services/worker` should both call shared code in `libs/`, not duplicate business logic.
- Do not make the worker call the API just to mutate platform state. Internal state changes should go through shared `application` and `db` code.
- Put the canonical database schema and Alembic setup in `libs/db`, not in `services/api` or `services/worker`.
- Keep provider-specific runtime code out of `api` and `worker`. It belongs in `libs/execution`.
- Keep the public API provider-neutral even when the execution layer supports multiple SDK adapters.
- Do not define reusable public API request/response models inline in `services/api/.../views.py`. Put them in `libs/contracts`. Route modules may keep only route-local HTTP translation or validation helpers.
- The public `dari` CLI lives in a separate repo. Do not reintroduce the CLI into this monorepo or make API/worker images, tests, or local workflows depend on a sibling CLI checkout.

## Working Rules

- Prefer updating docs and infra definitions in this repo over making undocumented product or platform changes.
- Do not revert unrelated user changes.
- Do not report a task as done until the working branch can merge cleanly with the latest `main` and the relevant tests and linter pass on that merged result.
- Before opening or updating a PR, run `bash scripts/run_predeploy_checks.sh` from the repo root in a shell with the required `DATABASE_*` env vars set, and fix any formatter changes it makes. If you are only validating formatting before push, run `uv run pre-commit run --all-files --show-diff-on-failure`; do not rely on `ruff check` alone because CI also enforces `ruff-format`.
- Treat `README.md` as the external product description and Linear as the internal implementation plan.
- For application settings and environment variables, define exactly one canonical variable name per setting. Do not add alias env vars or `AliasChoices(...)` compatibility shims unless the task explicitly requires a migration path.
- When a public API wire shape is used by more than one component, prefer a shared schema in `libs/contracts`. When a shape is only consumed by the standalone CLI, prefer keeping it in the CLI repo unless and until there is a truly standalone shared package for it.
- Keep branch history linear. Do not create merge commits on feature branches; rebase or cherry-pick onto the current target branch instead.
- Generate new Alembic revisions with `uv run alembic -c libs/db/alembic.ini revision --autogenerate`. Do not hand-write new migrations from scratch or copy old revision files as templates. If the generated migration is wrong, fix the SQLAlchemy metadata and regenerate. Only make minimal non-structural cleanup to the generated file afterward, such as import order or formatting required by repo lint rules.
- When a branch picks up a newer Alembic head from the target branch, repoint the new migration's `down_revision` to that current head to keep the migration graph linear. Do not add Alembic merge revisions unless the task explicitly requires one.
- When adding a durable resource that will later be referenced by public ID, persist ownership metadata on the resource at creation time so later read/materialization flows can enforce principal boundaries.
- Keep user-visible filenames and paths separate from internal storage keys. Normalize user-supplied names at ingress, and store provider-specific object locations as internal metadata rather than exposing them through the public API.
- For provider-prepared runtimes, `prepared_ref` is the durable Agent Host handle stored in the database, but it is not guaranteed to be the exact provider launch reference.
  - For E2B prepared runtimes:
    - `prepared_ref` is the durable Agent Host alias.
    - `metadata_json.build_id` identifies the exact prepared build.
    - the execution-time launch reference is `prepared_ref:build_id`.
    - `metadata_json.template_id` is an opaque E2B artifact ID for diagnostics or provider-native cleanup only.
  - Do not let generic call sites choose between `prepared_ref`, `build_id`, and `template_id` ad hoc. Provider adapters should derive the exact launch reference explicitly.
- Keep session behavior aligned with the current plan:
  - session state lives in the platform database
  - at most one active execution handles a session while it is in use
  - new messages are queued against the active session execution when it exists
  - idle sessions can stop active execution and later resume under the same `session_id`

## Terraform

- Use Terraform for any environment or infrastructure change.
- This includes changes to:
  - Cloud Run
  - Cloud SQL
  - buckets
  - service accounts and IAM
  - Artifact Registry
  - Secret Manager containers
  - VPC / networking / connectors
  - GitHub OIDC / Workload Identity bootstrap resources
- Do not make console-only env changes unless there is an emergency or a hard external blocker.
- If a console or `gcloud` change is unavoidable, reflect it back into Terraform as soon as possible.
- Keep `dev` and `prod` as separate Terraform environment roots. Do not introduce Terraform workspaces here.
- Commit `.terraform.lock.hcl` files. Do not commit `.terraform/` directories or state files.
- When adding new GCP resource types or load-balancer/networking features, check whether the GitHub Actions Terraform deployer service account needs additional project roles first. Do not assume the existing bootstrap IAM is sufficient.
- If an infrastructure change depends on new deployer permissions or new Google APIs, update `terraform/bootstrap/dev` and `terraform/bootstrap/prod` in the same change or explicitly call out that bootstrap must be applied before the environment stack can succeed in CI.

## Terraform Layout

- `terraform/bootstrap/dev` and `terraform/bootstrap/prod`
  - one-time bootstrap for state buckets, GitHub OIDC/WIF, and Terraform deployer service accounts
- `terraform/environments/dev` and `terraform/environments/prod`
  - main environment stacks
- `terraform/modules/*`
  - reusable modules

## CI / Deploys

- Normal Terraform apply flow is through GitHub Actions, not local apply.
- `dev` applies on push to `main`.
- `prod` applies via manual GitHub Actions workflow.
- If bootstrap resources change, local bootstrap apply may still be needed before CI can use them.
- Before merging infra that introduces new control-plane resources, anticipate the first CI apply failure mode: missing bootstrap IAM or missing enabled APIs. Check that proactively instead of waiting for the environment apply to discover it.

## Branching / Safety

- `main` is protected.
- Force pushes to `main` are disabled.
- Changes to `main` are intended to go through PRs with one review, except for current admin bypass behavior configured on GitHub.

## Current Infra Defaults

- GCP region default: `us-central1`
- GCP projects:
  - `dari-agent-host-dev`
  - `dari-agent-host-prod`
- Session idle timeout target: about 30 minutes, aligned with the E2B idle window

## When In Doubt

- Prefer the simpler implementation that preserves:
  - durable DB-backed session state
  - Terraform-managed infrastructure
  - reproducible CI-driven environment changes
