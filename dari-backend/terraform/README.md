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

- `bootstrap/dev` and `bootstrap/prod` now use remote GCS state in the same
  environment state bucket, under `terraform/bootstrap/<env>`.
- Bootstrap changes for the existing `dev` and `prod` environments should be
  applied via the manual GitHub Actions workflow `Bootstrap Terraform`.
- After bootstrap, normal environment `plan` and `apply` continue to run only
  in GitHub Actions.
- Each environment keeps its own Terraform state bucket and GitHub OIDC trust.
- No Terraform workspaces are used.

## Bootstrap

Bootstrap creates:

- the remote state bucket
- the GitHub Workload Identity Pool and Provider
- the Terraform deployer service account
- IAM bindings so GitHub Actions in `mupt-ai/agent-host` can impersonate that service account

For the already-created `dev` and `prod` environments in this repo, use the
manual GitHub Actions workflow:

- `Bootstrap Terraform` with `target_environment=dev`
- `Bootstrap Terraform` with `target_environment=prod`

The original local commands remain the fallback path for a brand-new
environment before its bootstrap state bucket and GitHub OIDC trust exist.

Local bootstrap for dev:

```bash
cd terraform/bootstrap/dev
terraform init
terraform apply
```

Local bootstrap for prod:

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

The `PR Checks` workflow uses the same GitHub environments as deploys, so Terraform configuration should live on the `dev` and `prod` environments rather than in duplicate repository-level `DEV_*` / `PROD_*` variables.

## Main stack

After bootstrap and GitHub environment setup, the normal workflow is:

- open a PR to run `PR Checks` and see Terraform plans for both envs when
  Terraform or workflow files changed
- merge to `main` to run `Deploy Dev`
- publish a non-draft, non-prerelease GitHub release for a tag on a commit from
  `main` to run `Deploy Prod`

If a stack change adds new permissions for the GitHub Actions Terraform
deployer, apply the matching `terraform/bootstrap/<env>` change before rerunning
the environment deploy. The reusable deploy workflow now fails early when the
Terraform deployer is missing any required bootstrap IAM role.

Terraform provisions database infrastructure, but it does not run Alembic
schema migrations. Treat schema upgrades as a separate application operation.

The main stack provisions:

- Artifact Registry
- VPC, subnet, private service access, and Serverless VPC Access
- Cloud SQL for PostgreSQL with private IP
- GCS app data bucket
- Secret Manager secret containers
- Cloud KMS key material for encrypted runtime credentials
- runtime service account
- public Cloud Run API service
- public Cloud Run Dari routing service
- private Cloud Run worker pool for Flue sessions
- optional global HTTPS load balancer in front of the API and routing services
- legacy Temporal Cloud namespace management

## Temporal Cloud

Temporal Cloud namespace management is still present in both environment roots for the existing deployed namespaces. New Flue session execution does not use the legacy workflow path.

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

Local Terraform commands that intentionally change Temporal Cloud resources should export:

- `TEMPORAL_CLOUD_API_KEY`
- optionally `TEMPORAL_CLOUD_ALLOWED_ACCOUNT_ID` while actively working on Temporal Cloud changes

Do not set `TEMPORAL_CLOUD_ALLOWED_ACCOUNT_ID` in routine GitHub Actions app deploys or PR plans. The Temporal provider validates it by calling Temporal Cloud during provider configuration, which makes unrelated `-refresh=false` deploys depend on the short-lived bootstrap key.

GitHub Actions should be configured with:

- environment variables:
  - `GCP_PROJECT_ID`
  - `GCP_PROJECT_NUMBER`
  - `GCP_REGION`
  - `SENTRY_DSN_API`
  - `SENTRY_DSN_ROUTING`
  - `SENTRY_DSN_WORKER`
- environment secrets:
  - `TEMPORAL_CLOUD_API_KEY`
  - `E2B_API_KEY`
  - `FIREWORKS_API_KEY`
  - `OPENAI_API_KEY`
  - `ANTHROPIC_API_KEY`
  - `META_AI_API_KEY` (Meta AI API)
  - `RESEND_API_KEY` (for organization invitation emails)
  - `POSTHOG_API_KEY` (prod only)
  - `STRIPE_SECRET_KEY`
  - `STRIPE_WEBHOOK_SECRET`

PR Terraform plans set `TF_VAR_manage_runtime_secret_versions=false`, so they do not require duplicate repository-level runtime provider keys. Deploy workflows keep using environment-scoped runtime secrets.

If both environments live in the same Temporal Cloud account, both account ID
variables can use the same value. Likewise, the same bootstrap API key can be
used for both environments if that key has the required permissions.

## API ingress

- `dev` serves the API at `https://dev-api.dari.dev`
- `prod` serves the API at `https://api.dari.dev`

## Routing ingress

- `dev` serves the routing API at `https://dev-routing.dari.dev`
- `prod` serves the routing API at `https://routing.dari.dev`
- The routing hostnames use the same shared global HTTPS load balancer IP as
  the API/web front door. DNS must point those hostnames at the
  `routing_load_balancer_ip_address` output before Google-managed certificates
  can become active.

## Database migrations

- Alembic migrations live in `libs/db/alembic`.
- Local development runs migrations against the Docker Compose Postgres
  instance documented in `libs/db/README.md`.
- CI validates the migration chain against an ephemeral Postgres instance in
  the `PR Checks` workflow.
- The main stack provisions a Cloud Run Job named `agent-host-db-migrate` for
  Alembic migrations and a separate `agent-host-public-eval-sync` job for
  public benchmark eval refreshes.
- `Deploy Dev` runs on pushes to `main` for deploy-relevant changes and performs
  the full sequence for `dev`: tests, Terraform apply, migration image build,
  migration job execution, public eval sync, runtime deploy, and verification.
- `Deploy Prod` runs when a non-draft, non-prerelease GitHub release is
  published for a tag on a commit already on `main`, and runs the same full
  sequence against `prod`.
- Terraform continues to own the API service, worker pools, migration job, and
  public eval sync job infrastructure, while runtime image rollouts for the API
  service, routing service, worker pools, and jobs use `gcloud` deploy/update
  commands because Terraform intentionally ignores those image fields.
- Application rollouts must not assume a new schema is present until the
  matching Alembic migration has been applied in that environment.

The migration job runs inside GCP with the same VPC connector used by the API
service so it can reach the private-IP Cloud SQL instance without exposing the
database publicly.

## Placeholder image

The Terraform stack deploys default placeholder images so infra can be created before the app image pipelines exist:

- `us-docker.pkg.dev/cloudrun/container/hello`
- `us-docker.pkg.dev/cloudrun/container/worker-pool`

Those placeholder values remain in Terraform for bootstrap; ongoing API and
worker image rollouts are handled by the deploy workflows rather than by
Terraform. The routing service uses the same placeholder-image pattern.
