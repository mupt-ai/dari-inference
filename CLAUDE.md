# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Also read `AGENTS.md` in the repo root — it holds the canonical rules on
layering, Terraform, branching, and the compose-based e2e test flow. Don't
restate things that live there.

## Package management

Python: **`uv` only** — never invoke `pip`, `pip install`, or `python -m venv`
directly. Use `uv sync --group dev --frozen` to install, `uv add pkg` to add,
`uv run <cmd>` to execute.

The repo is a uv workspace: the root `pyproject.toml` exposes the shared
`agent_host.*` libraries as a single installable package (`libs/*/src/...`
mapped via `[tool.setuptools.package-dir]`). Each service under `services/*`
has its own `pyproject.toml` and `.venv`; running tests from within a service
requires `uv sync` inside that service first.

The TypeScript service under `services/pi-worker` uses `bun` for local install
and `npm test`/`tsx` for the test runner. Dependencies include the private
`@mupt-ai/pi-coding-agent` package from GitHub Packages, so local installs
need `GITHUB_TOKEN` or a local `pi-mono` checkout via `PI_MONO_PATH` (see
`services/pi-worker/README.md`).

## Common commands

```bash
# Install dev deps (root workspace)
uv sync --group dev --frozen

# Shared-library tests (fast, sqlite-in-memory)
uv run pytest tests

# Single test / filter
uv run pytest tests/application/test_publishing.py -k built_in_tools -q

# Lint + format
uv run ruff format .
uv run ruff check libs tests

# Full predeploy gate (mirrors what CI runs)
bash scripts/run_predeploy_checks.sh

# Pre-commit hooks (also run on git commit / push after `uv run pre-commit install`)
uv run pre-commit run --all-files

# Per-service tests (cd first; separate venvs)
(cd services/api && uv sync --group dev --frozen && uv run pytest -q)
(cd services/worker && uv sync --group dev --frozen && uv run pytest -q)

# Alembic (schema lives in libs/db; always use --autogenerate)
uv run alembic -c libs/db/alembic.ini revision --autogenerate -m "..."
uv run alembic -c libs/db/alembic.ini upgrade head

# Pi-worker TS tests (requires @mupt-ai registry auth)
(cd services/pi-worker && bun install && npm test)
```

`scripts/run_predeploy_checks.sh` is the source of truth for CI's predeploy
gate. If you need to reproduce a CI failure, run it — don't invent an
alternative.

## End-to-end testing via Compose

For changes that cross service boundaries (publish path, Temporal workflow,
pi-worker tool execution), unit tests are insufficient. See AGENTS.md →
"End-to-end testing via Compose" for the full recipe. Key pattern:

```bash
TEMPORAL_HOST_PORT=27233 TEMPORAL_UI_HOST_PORT=28233 API_HOST_PORT=28081 \
  docker compose up -d --build postgres temporal db-migrate api

docker compose exec -T api uv run python - < scripts/<your-script>.py
```

The stdin pipe avoids `docker cp` churn and always uses the latest local copy.
Existing example: `scripts/e2e_publish_builtin_tools.py`.

## Architecture

### Services

- **`services/api`** — FastAPI control plane. Public `/v1` routes for agents,
  sessions, messages, files, credentials, source snapshots. Dispatches
  long-running work to Temporal via `AgentPublishingService`, `SessionService`,
  etc. Must not run long-running execution inline.
- **`services/worker`** — Python Temporal worker for session lifecycle.
  `app/workflow/session_workflow.py` owns the durable session loop, which
  dispatches per-turn work to activities in `app/activities.py`.
- **`services/pi-worker`** — TypeScript Temporal worker that hosts the
  deterministic pi-coding-agent workflow kernel. Handles
  `stepWorkflowState` / `initializeWorkflowState` / snapshot capture. Does NOT
  execute tools or provider calls — it surfaces them as
  `toolExecutionRequests` / `preparedProviderRequest` back to the Python
  worker.

### Shared libraries (called by both services)

- **`libs/application`** — use-case layer. `AgentPublishingService` (+
  `InlineAgentPublishingService`), `SourceSnapshotService`, `SessionService`.
  Bridges manifest parsing → runtime_metadata → DB persistence. Never imports
  from a service.
- **`libs/contracts`** — wire shapes that cross boundaries:
  `AgentManifest`, API request/response bodies, Temporal activity payloads.
  Put shared request/response models here, not inline in `services/api/.../views.py`.
- **`libs/domain`** — entities and state machines (session status transitions,
  source-snapshot status, prefixed IDs).
- **`libs/db`** — SQLAlchemy models, Alembic migrations, `async_sessionmaker`
  setup. Canonical schema lives here; services do not re-declare models.
- **`libs/execution`** — provider adapters: E2B client + prepared runtime
  builder, session sandbox manager, object store, pi tool execution
  (`execution/pi/tool_sandbox_executor.py`), managed runtime config schema
  (`execution/runtime/managed.py`). Keep all provider-specific code here.

### Managed pi publish flow (cross-cutting)

1. **Authoring** — `dari.yml` under the agent project root declares
   `name`, `harness: pi`, `instructions.system`, `runtime.dockerfile`,
   `sandbox`, `llm`, and `tools:` (mixed built-in + custom-override).
2. **Manifest parse** — `libs/application/.../bundle_inspection.py` splits
   `tools:` entries by the presence of `path:` into `BuiltInTool` (pi
   built-ins: read/bash/edit/write/grep/find/ls) and `CustomTool` (under
   `tools/<name>/`). `kind` is required for custom overrides, optional for
   built-ins.
3. **Publish** — `AgentPublishingService.create_agent` /
   `publish_agent_version` runs `_finalize_runtime_metadata`:
   merges system prompt AND tool profile (`_merge_manifest_tool_profile`)
   into `runtime_metadata.agent_host.managed_resources.*`, then adds the
   sandbox prepared-runtime reference. Writes to `versions.runtime_metadata_json`.
4. **Runtime config** — `libs/execution/.../runtime/managed.py` parses the
   stored metadata into `ManagedRuntimeConfig` and serializes
   `toolProfile.builtinTools` / `systemPrompt` for the sandbox's
   `.dari/agent-resources/runtime-config.json`.
5. **Session turn** — Python session worker kicks a Temporal workflow.
   `services/pi-worker` runs `stepWorkflowState`, which returns
   `toolExecutionRequests`. The Python worker executes them via
   `RUN_PI_TOOL_CALL_ACTIVITY_NAME` → `PiToolSandboxExecutor.execute_tool_call`.
   **Pi's TypeScript `execute()` functions are never actually called in agent-host**;
   the Python sandbox executor reimplements read/bash/edit/write/grep/find/ls
   against `sandbox.read_file` / `sandbox.write_file` / `sandbox.run_command`.
   Pi's TS definitions are only used for schemas, descriptions, and system-prompt
   snippets sent to the LLM.

This split matters when modifying tool behavior: the LLM-facing schema lives
in pi's TS files (external repo, `pi-mono/packages/coding-agent/src/core/tools/`),
but the actual implementation that runs lives in
`libs/execution/src/agent_host/execution/pi/tool_sandbox_executor.py`. Keep
field names (e.g. `oldText`/`newText` for edit) in sync across the two sides.

## Layering rules (enforced by AGENTS.md)

- `services/api` and `services/worker` must call shared code in `libs/`.
  Duplicating business logic across services is a fail.
- Worker must not call the API to mutate state — go through shared
  `application` + `db` code.
- Provider-specific code stays in `libs/execution`, not in `api`/`worker`.
- API route modules are thin: parse → call application service → translate
  error. Reusable request/response shapes belong in `libs/contracts`, not
  inline in views.

## Notable gotchas

- **Alembic migrations**: always `--autogenerate` from SQLAlchemy metadata.
  If the generated migration is wrong, fix the model and regenerate. When
  rebasing, repoint `down_revision` to the new head rather than adding a merge
  revision.
- **Compose port collisions**: temporal's default 7233/8233 collide with a
  system OrbStack temporal on most dev machines — override `TEMPORAL_HOST_PORT`
  and `TEMPORAL_UI_HOST_PORT`.
- **Compose volumes are durable** (`agent-host-postgres-data`): e2e scripts
  that seed orgs should use fresh UUIDs per run, not stable IDs.
- **`ALLOW_TEST_API_KEYS=true`** (set in compose): any non-JWT bearer token
  auto-provisions a fresh org via `ensure_test_api_key`. Useful for ad-hoc
  curl tests.
