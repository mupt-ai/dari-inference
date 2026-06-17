# `libs/db`

Local database development uses a local Postgres 16 container, not the shared
Cloud SQL instance.

Alembic migrations live under `libs/db/alembic`. Keep schema history here so
`services/api`, `services/flue-worker`, and CI all use one canonical migration
chain.

## Local Postgres

Start the local stack:

```bash
docker compose up --build
```

This starts Postgres, runs `alembic upgrade head` in the dedicated
`db-migrate` service, and then starts the API once migrations complete
successfully.

By default Compose lets Docker choose an available host port for Postgres. Show
the assigned port after startup with:

```bash
docker compose port postgres 5432
```

If you want a fixed host port instead, set it before starting Compose:

```bash
export POSTGRES_HOST_PORT=54330
docker compose up --build
```

The Postgres container creates the local database, user, and password
automatically on first startup from the `POSTGRES_*` values in `compose.yml`.

If you want a fresh local database, remove the volume and start again:

```bash
docker compose down -v
docker compose up --build
```

Export the local-only connection settings:

```bash
export DATABASE_HOST=127.0.0.1
export DATABASE_PORT="$(docker compose port postgres 5432 | sed 's/.*://')"
export DATABASE_NAME=agent_host
export DATABASE_USER=agent_host_app
export DATABASE_PASSWORD=agent_host_dev
```

Create a new migration from the current SQLAlchemy metadata:

```bash
uv run alembic -c libs/db/alembic.ini revision --autogenerate -m "describe change"
```

Alembic revisions in this repo should be generated from metadata, not written by
hand. If the generated migration needs structural cleanup, fix the SQLAlchemy
models first and regenerate instead of editing the revision logic manually.

Run the migrations manually against the local database:

```bash
uv run alembic -c libs/db/alembic.ini upgrade head
```

The current `0001_baseline` revision creates the durable resource tables in
this worktree.

Show the current Alembic revision:

```bash
uv run alembic -c libs/db/alembic.ini current
```

If you want to roll back to base:

```bash
uv run alembic -c libs/db/alembic.ini downgrade base
```

Create a new migration revision when the SQLAlchemy metadata changes:

```bash
uv run alembic -c libs/db/alembic.ini revision -m "add sessions table"
```

Write the upgrade and downgrade logic in the generated revision file under
`libs/db/alembic/versions/`.

Stop the local database:

```bash
docker compose down
```

## Local connection settings

- host: `127.0.0.1`
- port: random host port by default, `5432` inside Compose
- database: `agent_host`
- user: `agent_host_app`
- password: `agent_host_dev`

This keeps normal development local. Use the shared Cloud SQL `dev` instance
only for environment-level verification.

## CI validation

GitHub Actions validates the migration chain against an ephemeral Postgres 16
instance in the `PR Checks` workflow. CI runs:

```bash
uv run alembic -c libs/db/alembic.ini upgrade head
uv run alembic -c libs/db/alembic.ini current
uv run alembic -c libs/db/alembic.ini downgrade base
```

CI does not apply migrations to the shared `dev` or `prod` databases.

## Environment migrations

Shared environment migrations run through a Terraform-managed Cloud Run Job in
the target GCP project.

- `dev`: the `Deploy Dev` workflow runs on pushes to `main` for deploy-relevant
  changes. It runs tests first, applies Terraform, builds and applies the
  migration image, executes the Cloud Run job, deploys the runtime images, and
  verifies the result.
- `prod`: the `Deploy Prod` workflow runs the same phases when a `v*` tag is
  pushed for a commit already on `main`.

This keeps the actual database connection inside GCP so the job can reach the
private-IP Cloud SQL instance over the Serverless VPC connector.
