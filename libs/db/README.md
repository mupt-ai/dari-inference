# `libs/db`

Local database development uses a local Postgres 16 container, not the shared
Cloud SQL instance.

## Local Postgres

Start Postgres:

```bash
docker compose up -d postgres
```

The container creates the local database, user, and password automatically on
first startup from the `POSTGRES_*` values in `compose.yml`.

If you want a fresh local database, remove the volume and start again:

```bash
docker compose down -v
docker compose up -d postgres
```

Export the local-only connection settings:

```bash
export DATABASE_HOST=127.0.0.1
export DATABASE_PORT=54329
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

Run the baseline migration against the local database:

```bash
uv run alembic -c libs/db/alembic.ini upgrade head
```

Show the current Alembic revision:

```bash
uv run alembic -c libs/db/alembic.ini current
```

If you want to roll back to base:

```bash
uv run alembic -c libs/db/alembic.ini downgrade base
```

Stop the local database:

```bash
docker compose down
```

## Local connection settings

- host: `127.0.0.1`
- port: `54329`
- database: `agent_host`
- user: `agent_host_app`
- password: `agent_host_dev`

This keeps normal development local. Use the shared Cloud SQL `dev` instance
only for environment-level verification.
