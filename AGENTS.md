# AGENTS.md

This repository is the planning and implementation home for Agent Host.

## Repo Context

- Product name: `Agent Host`
- CLI name: `dari`
- Primary deploy model: CLI-first source deploys
- Current infra target: Google Cloud
- Environments: `dev` and `prod`
- Terraform root: `terraform/`

## Working Rules

- Prefer updating docs and infra definitions in this repo over making undocumented product or platform changes.
- Do not revert unrelated user changes.
- Treat `README.md` as the external product description and `PLAN.md` as the internal implementation plan.
- Keep session behavior aligned with the current plan:
  - session state lives in the platform database
  - at most one active execution handles a session while it is in use
  - new messages are queued against the active session execution when it exists
  - idle sessions can stop active execution and later resume under the same `session_id`

## Terraform

- Use Terraform for any environment or infrastructure change.
- This includes changes to:
  - Cloud Run
  - Cloud SQL
  - buckets
  - service accounts and IAM
  - Artifact Registry
  - Secret Manager containers
  - VPC / networking / connectors
  - GitHub OIDC / Workload Identity bootstrap resources
- Do not make console-only env changes unless there is an emergency or a hard external blocker.
- If a console or `gcloud` change is unavoidable, reflect it back into Terraform as soon as possible.
- Keep `dev` and `prod` as separate Terraform environment roots. Do not introduce Terraform workspaces here.
- Commit `.terraform.lock.hcl` files. Do not commit `.terraform/` directories or state files.

## Terraform Layout

- `terraform/bootstrap/dev` and `terraform/bootstrap/prod`
  - one-time bootstrap for state buckets, GitHub OIDC/WIF, and Terraform deployer service accounts
- `terraform/environments/dev` and `terraform/environments/prod`
  - main environment stacks
- `terraform/modules/*`
  - reusable modules

## CI / Deploys

- Normal Terraform apply flow is through GitHub Actions, not local apply.
- `dev` applies on push to `main`.
- `prod` applies via manual GitHub Actions workflow.
- If bootstrap resources change, local bootstrap apply may still be needed before CI can use them.

## Branching / Safety

- `main` is protected.
- Force pushes to `main` are disabled.
- Changes to `main` are intended to go through PRs with one review, except for current admin bypass behavior configured on GitHub.

## Current Infra Defaults

- GCP region default: `us-central1`
- GCP projects:
  - `dari-agent-host-dev`
  - `dari-agent-host-prod`
- Session idle timeout target: about 30 minutes, aligned with the E2B idle window

## When In Doubt

- Prefer the simpler implementation that preserves:
  - durable DB-backed session state
  - Terraform-managed infrastructure
  - reproducible CI-driven environment changes
