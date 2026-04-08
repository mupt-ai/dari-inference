# `services/worker`

`services/worker` is the Temporal-backed background execution service for Dari.

It owns:

- Temporal worker startup and polling
- session workflow execution and wake handling
- worker-local health serving for Cloud Run

It does **not** own public HTTP routing, request auth, or reusable business
logic. Per [`AGENTS.md`](../../AGENTS.md), those stay in `services/api` and
`libs/`.

## Current role

The worker currently runs the durable per-session workflow used by async
message submission. The API is responsible for starting or waking the workflow;
the worker is responsible for polling the Temporal task queue and keeping that
execution alive.

## Runtime configuration

The worker reads its settings from [`app/settings.py`](./app/settings.py).

Required environment variables:

- `TEMPORAL_ADDRESS`
- `TEMPORAL_NAMESPACE`

Optional environment variables:

- `APP_ENV`
- `LOG_LEVEL`
- `HEALTH_PORT`
- `TEMPORAL_API_KEY`
- `TEMPORAL_TASK_QUEUE`
- `SESSION_IDLE_TIMEOUT_SECONDS`

If `TEMPORAL_TASK_QUEUE` is unset, it defaults to `dari-sessions-<APP_ENV>`.

## Local development

From `services/worker/`:

```bash
uv sync --group dev --frozen
uv run python -m app
```

Useful commands:

```bash
uv run ruff check app tests
uv run pytest -q
```

The worker does not expose the public API. Its HTTP listener is only the small
health endpoint used by the container runtime.

## Deploy path

- [`Dockerfile`](./Dockerfile) is the production image
- Terraform provisions a Cloud Run service named `agent-host-worker`
- the shared runtime deploy workflow builds and deploys the worker image for
  `dev`
- a published GitHub release runs the same deploy path for `prod`

The Cloud Run worker keeps one warm instance by default so Temporal polling
continues even when there is no inbound HTTP traffic.
