# `libs/db`

Local database development uses a local Postgres 16 container, not the shared
Cloud SQL instance.

Alembic migrations live under `libs/db/alembic`. Keep schema history here so
`services/api` and CI all use one canonical migration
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

## Deployed Environment Human Diagnostics

Approved members of `production-db-readers@mupt.ai` can query the curated
diagnostics schema in either deployed environment without a shared database
password:

```bash
bash scripts/cloud_psql_readonly.sh dev
bash scripts/cloud_psql_readonly.sh prod
```

Run either command from `dari-backend/`. The helper uses the active `gcloud`
account, opens an IAP-only SSH forwarding tunnel through the selected
environment's `agent-host-db-bastion`, obtains a short-lived Cloud SQL IAM
login token, and launches `psql` with read-only transactions and query
timeouts. Each bastion has no public IP, database credentials, service account,
or interactive shell.

The account must be an explicitly approved member of the Workspace group.
Being in the broader `mupt.ai` domain does not grant access. Add and remove
members in Google Admin; Terraform manages what the group can access.

The session's search path starts with `diagnostics`, which contains explicit
read-only views over every application table. The views expose operational
state, including credential ownership and KMS metadata, while omitting
credential ciphertext, API-key verifier hashes, router provider-key ciphertext,
and credential-value fingerprints. Direct access to the source tables remains
denied, so future columns are not exposed until a reviewed diagnostics view is
updated. The script also disables local `psql` history.

Retained, non-ZDR routing payloads remain in each environment's routing-log
bucket. Resolve the reviewed pointer from `diagnostics.routing_requests` and
stream one object without saving it locally with:

```bash
bash scripts/cloud_routing_blob_readonly.sh dev rreq_0123456789abcdef0123456789abcdef --request
bash scripts/cloud_routing_blob_readonly.sh prod rreq_0123456789abcdef0123456789abcdef --response
bash scripts/cloud_routing_blob_readonly.sh prod rreq_0123456789abcdef0123456789abcdef --selector-prompt
bash scripts/cloud_routing_blob_readonly.sh prod rreq_0123456789abcdef0123456789abcdef --selector-output
```

The helper rejects ZDR rows, missing objects, and pointers outside the expected
environment routing-log bucket. Request blobs report their persisted format;
responses remain in the client-facing source protocol. Bucket access uses the
active `gcloud` identity directly and does not grant KMS, Secret Manager, write,
or delete permissions.

Prerequisites:

- `gcloud`, `psql`, `nc`, and `jq`
- an active approved Google account (`gcloud auth login` if needed)
- the Terraform-managed access resources deployed in the selected environment

To use a different local port:

```bash
DARI_DB_LOCAL_PORT=55433 bash scripts/cloud_psql_readonly.sh dev
```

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
