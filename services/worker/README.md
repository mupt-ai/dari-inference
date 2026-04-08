# `services/worker`

`services/worker` is the Temporal-backed background execution service for Dari.

It owns:

- Temporal worker startup and polling
- session workflow execution and wake handling
- worker-local health serving for Kubernetes probes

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
health endpoint used by the Kubernetes deployment.

## Deploy path

- [`Dockerfile`](./Dockerfile) is the production image
- Terraform provisions the GKE Autopilot cluster and runtime service account
  used by the worker deployment
- [`deploy/helm/agent-host-worker/`](../../deploy/helm/agent-host-worker/) is
  the deployment chart installed by GitHub Actions
- `Deploy Worker to GKE` builds and deploys the worker image for `dev`
- a published GitHub release runs the same worker deploy path for `prod`

The worker is not fronted by a public service. Kubernetes keeps the deployment
running so Temporal polling continues between incoming session events.
