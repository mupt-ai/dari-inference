# Terraform

This directory provisions the GCP foundation for the Dari backend.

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
- IAM bindings so GitHub Actions in `mupt-ai/dari-mono` can impersonate that service account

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

## Runtime capacity and rollout safety

Production defaults: API concurrency 8, pool 10 with zero overflow and a 1-second
checkout wait, max 8 instances; routing concurrency 16, max 16 instances, each
routing instance holding an Activity reader pool of 2 and a routing writer pool
of 3. Lower concurrency lets Cloud Run scale on I/O pressure rather than waiting
for CPU. Each API container runs one Uvicorn process; adding workers multiplies
its pools.

Production `SHOW max_connections` was verified as 400 on 2026-10-13, with 3
superuser-reserved slots. The API and routing allocation is 340, not the whole
DB limit. The plan rejects `(2 * API max instances + 1) * API pool size +
(2 * routing max instances + 1) * (Activity pool + writer pool) > allocation`:
current settings budget 170 API slots and 165 routing slots (335) for two full
revisions of each plus one overshoot instance, leaving 65 of 400 for jobs,
operators, reserved sessions and further overshoot. Dev allocates 100 (75 used
with max 2 of each). Recheck actual DB settings and other consumers
before changing these values or the DB tier. Cloud Run revision caps can be
briefly exceeded; this arithmetic is headroom, not a hard database admission
controller or a throughput guarantee. Do not increase DB max_connections to
justify an unsafe cap.

Credential resolution reuses the request session instead of holding one pool
slot while requesting another. It flushes changes; the internal resolve route
supplies a transaction-owner callback to commit rotating OAuth tokens immediately,
before later router preparation can fail and discard an already-rotated token.
Other callers retain transaction ownership. The route also commits usage stamps
before catalog/credit work, releasing refresh row locks. Credential last-used writes are throttled to five minutes.
An occasional shared-key stamp burst remains possible; token-refresh row locking
is retained to prevent racing refresh-token rotations. Pool overload returns a
sanitized retryable 503 instead of waiting 30 seconds beyond routing's 5-second
deadline. No automatic retry of billable completion requests is added.

Before rollout, obtain a reviewed CI plan artifact and approval. No DB schema,
tier or max_connections change is required. Apply concurrency, bounded pool and
session fix together; old/new revision overlap is included above. In a test org,
run provider-free concurrent resolve/ingest traffic, then an explicitly approved
parallel SelfBench test. Watch API pool-busy counts, resolve latency (p95/p99
below 5 seconds), DB CPU/connections/locks and Cloud Run instance counts. Stop
if the DB saturates even below its connection limit. Roll back to the previous
revision/config if necessary, keeping the revision overlap budget during rollback.
Production capacity cannot be proven by offline tests alone.

Offline capacity tests require Terraform >= 1.7 (config runtime floor remains
1.5); they mock providers and make no cloud changes:

```bash
terraform fmt -check -recursive
(cd modules/agent_host_stack && terraform init -backend=false && terraform test)
(cd environments/prod && terraform init -backend=false && terraform validate)
(cd environments/dev && terraform init -backend=false && terraform validate)
```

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
- optional global HTTPS load balancer in front of the API and routing services

### Human Deployment Diagnostics

The dev and prod stacks each provision a private, IAP-only SSH forwarding VM
for members of `production-db-readers@mupt.ai`. Terraform owns each VM,
narrowly scoped firewall rules, IAM bindings, Cloud SQL IAM group user, and IAM
database authentication flag. The VMs have no public IP, service account,
database credentials, or interactive shell; each can forward only to its own
environment's Cloud SQL private IP on port `5432`.

The Workspace group must exist before applying either stack. Manage group
membership in Google Admin rather than Terraform so adding or removing an
approved engineer does not require an infrastructure deployment. Before the
first environment apply containing these resources, apply the matching
bootstrap change so the Terraform deployer has Compute instance and IAP admin
permissions.

The database migration creates the non-login diagnostics reader role and
explicit non-secret views over every application table after Terraform creates
the Cloud SQL IAM group user. Operators connect with
`scripts/cloud_psql_readonly.sh`; no application database password is
distributed.

The same group receives `roles/storage.objectViewer` on each environment's
routing-log bucket so retained, non-ZDR request, response, and selector blobs
can be inspected through `scripts/cloud_routing_blob_readonly.sh`. These
bindings do not grant access to app-data buckets, Cloud KMS, Secret Manager, or
any write/delete operation. Database access traverses the environment's IAP
bastion; routing-blob reads use the approved engineer's active `gcloud`
identity directly.

GitHub Actions should be configured with:

- environment variables:
  - `GCP_PROJECT_ID`
  - `GCP_PROJECT_NUMBER`
  - `GCP_REGION`
  - `SENTRY_DSN_API`
  - `SENTRY_DSN_ROUTING`
- environment secrets:
  - `FIREWORKS_API_KEY`
  - `OPENAI_API_KEY`
  - `ANTHROPIC_API_KEY`
  - `META_AI_API_KEY` (Meta AI API)
  - `XAI_API_KEY` (xAI API)
  - `RESEND_API_KEY` (for organization invitation emails)
  - `POSTHOG_API_KEY` (prod only)
  - `STRIPE_SECRET_KEY`
  - `STRIPE_WEBHOOK_SECRET`

PR Terraform plans set `TF_VAR_manage_runtime_secret_versions=false`, so they do not require duplicate repository-level runtime provider keys. Deploy workflows keep using environment-scoped runtime secrets.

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

## Static marketing sites

- `dari.dev` and `www.dari.dev` use the existing `landing_page` bucket and backend bucket.
- `usedari.com` and `www.usedari.com` use a separate `business_landing_page` bucket and backend
  bucket so deploys cannot overwrite the developer site.
- Both sites share the production global load balancer IP and HTTPS proxy. Host rules select the
  appropriate backend bucket, and Google-managed certificates terminate TLS for each hostname.
- After the production Terraform apply creates the `usedari.com` resources, replace the current
  redirect-provider DNS records for both hostnames with records pointing to
  `business_landing_page_load_balancer_ip_address`. Google-managed certificates cannot become
  active until those DNS records resolve to the shared load balancer.
- The deployment workflow builds and syncs the business site only for production. Unknown
  paths use the bucket's `404.html` error page.

## Developer console

- `console.dari.dev` (prod) and `dev-console.dari.dev` (dev) serve the Dari Link developer console from the
  `console` bucket, on the shared load balancer. The deployment workflow builds it from
  `dari-frontend` (`bun run build:console`) and syncs it beside the app.
- Each hostname needs a DNS record pointing to the shared load balancer IP
  (`web_frontend_load_balancer_ip_address`) before its Google-managed certificate can become
  active, and its `/auth/callback` URL in the Supabase project's redirect allowlist before sign-in
  works there.
- Its origin is added to the API's CORS allowlist from `console_hostnames`.

## Consumer app

- `link.dari.dev` (prod) and `dev-link.dari.dev` (dev) serve Dari for the people using it (their plans
  and keys and connected apps, no organizations) from the `link-app` bucket, on the shared load balancer. The deployment workflow builds it from
  `dari-frontend` (`bun run build:link`) and syncs it beside the app.
- Each hostname needs a DNS record pointing to the shared load balancer IP
  (`web_frontend_load_balancer_ip_address`) before its Google-managed certificate can become
  active, and its `/auth/callback` URL in the Supabase project's redirect allowlist before sign-in
  works there.
- Its origin is added to the API's CORS allowlist from `link_app_hostnames`.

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
- Terraform continues to own the API service, migration job, and public eval
  sync job infrastructure, while runtime image rollouts for the API service,
  routing service, and jobs use `gcloud` deploy/update commands because
  Terraform intentionally ignores those image fields.
- Application rollouts must not assume a new schema is present until the
  matching Alembic migration has been applied in that environment.

The migration job runs inside GCP with the same VPC connector used by the API
service so it can reach the private-IP Cloud SQL instance without exposing the
database publicly.

## Placeholder image

The Terraform stack deploys default placeholder images so infra can be created before the app image pipelines exist:

- `us-docker.pkg.dev/cloudrun/container/hello`

Those placeholder values remain in Terraform for bootstrap; ongoing API image
rollouts are handled by the deploy workflows rather than by Terraform. The
routing service uses the same placeholder-image pattern.
