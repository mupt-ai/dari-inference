# `services/api`

`services/api` is the HTTP control-plane service for Dari.

It owns:

- FastAPI app assembly
- public HTTP routing
- request validation and auth shape
- API error responses
- request/response logging
- request ID propagation
- SSE streaming endpoints

It does **not** own shared business logic, database models, or execution/runtime
integration. Per [`AGENTS.md`](../../AGENTS.md), those belong in `libs/`.

The harness belongs to the control-plane side of the product model. This
service should accept requests, validate and persist intent, then start or
signal background harness work. It should not perform long-running execution or
sandbox work inline.

## Scope and boundaries

Keep `services/api` HTTP-focused.

- Put use-case logic in `libs/application`
- Put domain rules and state transitions in `libs/domain`
- Put SQLAlchemy models, repositories, and Alembic in `libs/db`
- Put shared request/response schemas and payloads in `libs/contracts`
- Put provider/runtime-specific execution code in `libs/execution`

Do not put long-running execution logic in route handlers. The API should start
or signal background work, not perform it inline.

## Current status

This service now owns the current public control-plane surface.

- `GET /healthz` is implemented
- `POST /v1/agents` creates an agent and its initial active version
- `POST /v1/agents/{agent_id}/versions` publishes a new version
- `POST /v1/agents/{agent_id}/sessions` creates a session from the active version
- `POST /v1/agents/{agent_id}/messages` creates a session and appends its first user message
- `GET /v1/sessions/{session_id}` returns the canonical session record
- `POST /v1/sessions/{session_id}/events` appends session events and wakes background execution
- `GET /v1/sessions/{session_id}/events` lists persisted session events
- `GET /v1/sessions/{session_id}/transcript` returns a renderable session transcript/timeline
- `GET /v1/sessions/{session_id}/stream` streams session events over SSE
- `GET /v1/sessions/{session_id}/messages` lists durable messages for a session
- `GET /v1/messages/{message_id}` fetches one durable message
- `POST /v1/files` uploads reusable message assets
- source bundles posted by the CLI are persisted as source snapshots before
  publish
- auth, organization, credential, and execution-backend routes are also mounted
  under `/v1`

The important boundary has not changed: HTTP handlers stay thin and call shared
code from `libs/` for persistence and publish behavior.

## Layout

```text
services/api/
  Dockerfile
  Dockerfile.dev
  pyproject.toml
  app/
    __main__.py
    constants.py
    dependencies.py
    errors.py
    lifespan.py
    logging.py
    main.py
    settings.py
    middleware/
      access_log.py
      request_id.py
    routes/
      health.py
      v1/
        __init__.py
        agents/
          views.py
        files/
          views.py
        messages/
          views.py
        sessions/
          views.py
  tests/
```

## Request flow

Normal startup and request flow looks like this:

1. `python -m app` runs [`app/__main__.py`](./app/__main__.py)
2. `__main__.py` loads settings, configures logging, and starts Uvicorn
3. Uvicorn imports [`app/main.py`](./app/main.py) and calls `create_app()` as an app factory
4. `create_app()` assembles the FastAPI app without relying on a module-level global app object
5. Lifespan startup in [`app/lifespan.py`](./app/lifespan.py) attaches settings and logs startup
6. Middleware runs around each HTTP request
7. Routing dispatches to `health.py` or the `/v1` route groups
8. Exception handlers in [`app/errors.py`](./app/errors.py) translate failures into stable JSON responses

## App assembly

[`app/main.py`](./app/main.py) is the composition root.

It does five important things:

- resolves typed settings
- installs structured logging
- creates the FastAPI app with lifespan hooks
- registers middleware and exception handlers
- mounts `/healthz` and `/v1`

Keep `main.py` boring. If logic starts growing there, it probably belongs in a
smaller module.

## Settings

[`app/settings.py`](./app/settings.py) is the only settings layer for this
service.

Important behavior:

- defaults are production-safe
- runtime behavior is driven by explicit settings like `RELOAD`, `DATABASE_BACKEND`, and `TEMPORAL_CLIENT_BACKEND`
- docs and OpenAPI stay off unless `DOCS_ENABLED=true` and `OPENAPI_ENABLED=true`
- `PORT`, `HOST`, `LOG_LEVEL`, `CORS_ALLOW_ORIGINS`, and `REQUEST_ID_HEADER` are all configurable
- settings are cached process-wide via `get_settings()`

CORS notes:

- CORS is off unless `CORS_ALLOW_ORIGINS` is configured
- when enabled, the current policy allows cross-origin browser requests but does **not** allow credentialed CORS requests
- that is intentional for the current CLI/API-first product shape
- this policy is covered by a regression test in [`tests/test_app_config.py`](./tests/test_app_config.py) and should only be changed deliberately
- if a future dashboard talks directly to this API with browser session cookies from another origin, you would need to intentionally revisit this policy:
  - use an explicit origin allowlist
  - never use `"*"` with credentialed browser access
- if the dashboard and API share the same origin, CORS is not needed

## Routing

The public API prefix is fixed in [`app/constants.py`](./app/constants.py):

```python
PUBLIC_API_PREFIX = "/v1"
```

Do not make the public prefix runtime-configurable. The docs already treat
`/v1` as part of the product contract.

Current routers:

- [`app/routes/health.py`](./app/routes/health.py)
  - `GET /healthz`
- [`app/routes/v1/agents/views.py`](./app/routes/v1/agents/views.py)
- [`app/routes/v1/sessions/views.py`](./app/routes/v1/sessions/views.py)
- [`app/routes/v1/messages/views.py`](./app/routes/v1/messages/views.py)
- [`app/routes/v1/files/views.py`](./app/routes/v1/files/views.py)

Route-group ownership should follow the public URL structure:

- `agents/views.py`
  - `POST /v1/agents`
  - `POST /v1/agents/{agent_id}/versions`
  - `POST /v1/agents/{agent_id}/sessions`
  - `POST /v1/agents/{agent_id}/messages`
- `sessions/views.py`
  - `GET /v1/sessions/{session_id}`
  - `POST /v1/sessions/{session_id}/events`
  - `GET /v1/sessions/{session_id}/events`
  - `GET /v1/sessions/{session_id}/transcript`
  - `GET /v1/sessions/{session_id}/stream`
- `messages/views.py`
  - `GET /v1/sessions/{session_id}/messages`
  - `GET /v1/messages/{message_id}`
- `files/views.py`
  - `POST /v1/files`

That split matters. Session creation is agent-scoped in the URL, so it belongs
under `agents`, not `sessions`.

## Middleware

### Request IDs

[`app/middleware/request_id.py`](./app/middleware/request_id.py) does three
things:

- preserves a valid incoming `X-Request-Id`
- generates one when missing or invalid
- echoes it back in the response header

Accepted incoming request IDs are intentionally conservative:

- max length `128`
- allowed chars: letters, numbers, `.`, `_`, `-`

If a client sends anything outside that shape, the service falls back to a
generated `req_<uuid>` value.

### Access logging

[`app/middleware/access_log.py`](./app/middleware/access_log.py) emits one
structured log line per request:

- `request.completed`
- `request.failed`

Logged fields are intentionally small:

- method
- path
- status code
- duration
- request ID

We do **not** log bodies, auth headers, bearer tokens, or client IPs.

Both middleware layers are written as pure ASGI middleware, not
`BaseHTTPMiddleware`, so they are compatible with future streaming/SSE routes.

## Logging

[`app/logging.py`](./app/logging.py) defines the service logging behavior.

Important details:

- logs are structured JSON
- request IDs are attached via a `ContextVar`
- Uvicorn startup/shutdown/error logs are routed through the same JSON logger
- Uvicorn access logs are disabled because request logging is handled by middleware
- noisy runtime-only fields like `taskName` and `color_message` are stripped out

This service is intended to run cleanly on Cloud Run / Cloud Logging.

## Errors

[`app/errors.py`](./app/errors.py) installs global exception handlers for:

- `HTTPException`
- `RequestValidationError`
- generic unexpected exceptions

Unexpected exceptions are logged with stack traces on the server side, but the
client only gets:

```json
{
  "detail": "Internal server error",
  "request_id": "..."
}
```

Do not leak stack traces or raw internal exception data to clients.

## Auth shape

[`app/dependencies.py`](./app/dependencies.py) wires the public auth transport
shape and resolves it into shared auth contexts:

```http
Authorization: Bearer <api-key>
```

Current behavior:

- `get_bearer_token()` extracts the bearer token if present
- public resource routes resolve organization API keys through shared
  organization services
- user-management routes resolve browser-backed user sessions separately
- missing or invalid credentials return stable `401` responses

## Local development

### Run directly

From `services/api/`:

```bash
uv sync --group dev --frozen
RELOAD=true DOCS_ENABLED=true OPENAPI_ENABLED=true uv run python -m app
```

Useful commands:

```bash
uv run pytest -q
uv run ruff check app tests
```

### Run with Docker Compose

From the repo root:

```bash
docker compose up --build api
```

By default Compose lets Docker choose an available host port for the API. Show
the assigned port after startup with:

```bash
docker compose port api 8080
```

If you want a fixed host port instead, set it explicitly before startup:

```bash
export API_HOST_PORT=8081
docker compose up --build api
```

This uses [`Dockerfile.dev`](./Dockerfile.dev) and mounts `services/api/app`
into the container so local code changes trigger reload.

`compose.yml` is local-only. It is not part of the Cloud Run deploy path.

Local Compose now assigns placeholder bucket names for source snapshots and
files and uses the filesystem object store backend rooted at
`/tmp/agent-host-object-store`. Uploads still flow through the dev-only
`/_dev/object-upload/{token}` shim, but the stored blobs now survive API/worker
restarts inside the shared Docker volume.

### Local Postgres

If API work needs the local database container, see
[`libs/db/README.md`](../../libs/db/README.md).

## Docker images

- [`Dockerfile`](./Dockerfile)
  - production/runtime image
  - installs runtime deps only
  - runs as a non-root `app` user
- [`Dockerfile.dev`](./Dockerfile.dev)
  - local development image
  - installs dev dependencies
  - expects explicit local-dev settings from `compose.yml`

The production deploy path should use `Dockerfile`, not `Dockerfile.dev`.

## Tests

API tests live in [`tests/`](./tests).

Current coverage includes:

- settings and docs/OpenAPI behavior
- auth dependency behavior
- health endpoint behavior
- request ID propagation and validation
- structured logging behavior
- Uvicorn entrypoint/logging configuration
- streaming-response compatibility for middleware

Use [`tests/helpers.py`](./tests/helpers.py) for app construction in tests. It
defaults to:

- `DATABASE_BACKEND="sqlite_memory"`
- `TEMPORAL_CLIENT_BACKEND="in_memory"`
- docs disabled
- OpenAPI disabled

## How to add endpoints cleanly

When adding a real endpoint:

1. Put the route in the router module that matches the public URL structure
2. Keep the route handler thin
3. Put request/response schemas in `libs/contracts` once shared schemas exist
4. Call shared use-case logic in `libs/application`
5. Use `libs/db` for persistence
6. Add service-local HTTP tests in `services/api/tests`

Do not:

- put database models in `services/api`
- put long-running execution logic in route handlers
- make the worker call the API just to mutate state
- leak provider-specific runtime details into the public API layer

## Current expectations for coding agents

If you are modifying this service:

- preserve the `services/api` vs `libs/*` boundary
- keep `/v1` fixed
- keep middleware ASGI-native
- preserve structured JSON logging
- keep health responses minimal
- do not expand logging to include secrets, request bodies, or auth headers
- update tests when behavior changes

If the API surface grows enough that this README becomes stale, update it as
part of the same change.
