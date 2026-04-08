# Terraform

This directory provisions the GCP foundation for Agent Host.

## Layout

- `bootstrap/dev`: one-time bootstrap for `dari-agent-host-dev`
- `bootstrap/prod`: one-time bootstrap for `dari-agent-host-prod`
- `environments/dev`: main dev stack
- `environments/prod`: main prod stack
- `modules/bootstrap`: reusable bootstrap module
- `modules/agent_host_stack`: reusable app foundation module

## Operating model

- Run bootstrap once per environment from your machine.
- After bootstrap, normal `plan` and `apply` run only in GitHub Actions.
- Each environment keeps its own Terraform state bucket and GitHub OIDC trust.
- No Terraform workspaces are used.

## One-time bootstrap

Bootstrap creates:

- the remote state bucket
- the GitHub Workload Identity Pool and Provider
- the Terraform deployer service account
- IAM bindings so GitHub Actions in `mupt-ai/agent-host` can impersonate that service account

Run once for dev:

```bash
cd terraform/bootstrap/dev
terraform init
terraform apply
```

Run once for prod:

```bash
cd terraform/bootstrap/prod
terraform init
terraform apply
```

After each bootstrap, note the outputs:

- `project_id`
- `project_number`
- `terraform_service_account_email`
- `workload_identity_provider_name`

## GitHub configuration

Create GitHub environments:

- `dev`
- `prod`

Set these environment variables in each GitHub environment:

- `GCP_PROJECT_ID`
- `GCP_PROJECT_NUMBER`
- `GCP_REGION`

Recommended values:

- `dev.GCP_PROJECT_ID = dari-agent-host-dev`
- `prod.GCP_PROJECT_ID = dari-agent-host-prod`
- `dev.GCP_REGION = us-central1`
- `prod.GCP_REGION = us-central1`

The workflows derive these values from the naming convention:

- Workload Identity Pool ID: `github-actions`
- Workload Identity Provider ID: `github-actions`
- Terraform deployer service account: `terraform-deployer@<project>.iam.gserviceaccount.com`

Also set repository-level variables for the PR plan workflow:

- `DEV_GCP_PROJECT_ID`
- `DEV_GCP_PROJECT_NUMBER`
- `DEV_GCP_REGION`
- `PROD_GCP_PROJECT_ID`
- `PROD_GCP_PROJECT_NUMBER`
- `PROD_GCP_REGION`

This keeps PR plans unblocked by protected GitHub environments while still allowing `prod` applies to require approval.

## Main stack

After bootstrap and GitHub environment setup, the normal workflow is:

- open a PR to see Terraform plans for both envs
- merge to `main` to apply `dev` infra/db changes
- publish a GitHub release to deploy `prod` end-to-end from the tagged commit

The manual `prod` Terraform apply workflow still exists as an escape hatch for
infra-only changes, but the normal production rollout is release-driven.

Terraform provisions database infrastructure, but it does not run Alembic
schema migrations. Treat schema upgrades as a separate application operation.

The main stack provisions:

- Artifact Registry
- VPC, subnet, private service access, and Serverless VPC Access
- GKE Autopilot worker cluster with Secret Manager add-on enabled
- Cloud SQL for PostgreSQL with private IP
- GCS app data bucket
- Secret Manager secret containers
- runtime service account
- worker runtime service account for GKE
- public Cloud Run API service
- Cloud Run Job for Alembic migrations
- optional global HTTPS load balancer in front of the API service
- Temporal Cloud namespace management

## Temporal Cloud

Temporal Cloud namespace management is enabled in both environment roots.

Current defaults:

- `terraform/environments/dev` defaults the namespace name to `dari-agent-host-dev`
- `terraform/environments/prod` defaults the namespace name to `dari-agent-host-prod`
- both environments default to the `gcp-us-central1` Temporal Cloud region
- both environments enable API key authentication on the namespace

Before enabling Temporal Cloud in Terraform, create an initial bootstrap API key
manually in Temporal Cloud. Terraform uses that one-time bootstrap credential to
create and manage namespaces and other Temporal Cloud resources later.
The environment stacks now mint a namespace-scoped Temporal Cloud Service
Account plus API key for runtime SDK traffic, and inject that narrower runtime
credential into Cloud Run through Secret Manager.
Runtime SDK clients must use the fully qualified Temporal namespace ID
(`temporal_namespace_id`, for example `dari-agent-host-dev.<account-id>`), not
just the display name (`temporal_namespace_name`).

Local Terraform commands should export:

- `TEMPORAL_CLOUD_API_KEY`
- `TEMPORAL_CLOUD_ALLOWED_ACCOUNT_ID`

GitHub Actions should be configured with:

- environment variables:
  - `TEMPORAL_CLOUD_ALLOWED_ACCOUNT_ID`
- environment secrets:
  - `TEMPORAL_CLOUD_API_KEY`
- repository variables for the PR plan workflow:
  - `DEV_TEMPORAL_CLOUD_ACCOUNT_ID`
  - `PROD_TEMPORAL_CLOUD_ACCOUNT_ID`
- repository secrets for the PR plan workflow:
  - `DEV_TEMPORAL_CLOUD_API_KEY`
  - `PROD_TEMPORAL_CLOUD_API_KEY`

If both environments live in the same Temporal Cloud account, both account ID
variables can use the same value. Likewise, the same bootstrap API key can be
used for both environments if that key has the required permissions.

## API ingress

- `dev` serves the API at `https://dev-api.dari.dev`
- `prod` serves the API at `https://api.dari.dev`

## Database migrations

- Alembic migrations live in `libs/db/alembic`.
- Local development runs migrations against the Docker Compose Postgres
  instance documented in `libs/db/README.md`.
- CI validates the migration chain against an ephemeral Postgres instance in
  the `Database Migration Checks` workflow.
- The main stack provisions a Cloud Run Job named `agent-host-db-migrate`.
- `Deploy Dev Infra + DB Migrate` builds the migration image, applies the job image
  update, and executes the job after `dev` apply runs on `main`.
- `Deploy Prod Release` performs the same image update and execution as part of
  the release-driven `prod` rollout.
- Application rollouts must not assume a new schema is present until the
  matching Alembic migration has been applied in that environment.

The migration job runs inside GCP with the same VPC connector used by the API
service so it can reach the private-IP Cloud SQL instance without exposing the
database publicly.

## Worker deploys

- The worker cluster is provisioned by the main environment stack as a regional
  GKE Autopilot cluster.
- The worker workload itself is deployed separately from Terraform through the
  `Deploy Worker to GKE` GitHub Actions workflow.
- `Deploy Prod Release` runs the same worker deploy path for `prod` from the
  published release tag after the infra and migration phases complete.
- The worker deploy workflow builds `services/worker/Dockerfile`, reads the
  Temporal and cluster outputs from the matching Terraform environment root,
  and installs the Helm chart in `deploy/helm/agent-host-worker`.

## Placeholder image

The Terraform stack deploys a default placeholder API image so infra can be
created before the app image pipeline exists:

- `us-docker.pkg.dev/cloudrun/container/hello`

Replace `cloud_run_image` in the environment root later once the API build
pipeline is live.
