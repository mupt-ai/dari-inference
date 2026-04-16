# Dari

Dari is a control plane for durable agent APIs.

Today, the primary shipped path is a managed deployment flow for long-running
Pi agents: you point the `dari` CLI at an agent project, publish it once, and
get:

- A stable control-plane agent URL for creating and resuming sessions
- Durable session state for long-running conversations and tasks
- Managed publishing, auth, logs, and retries around harness-driven execution

The Pi harness is part of the control plane. When the harness needs actual
runtime execution, it uses a sandbox behind the scenes.

Agent projects currently use `harness: pi`. Custom tools can declare
`runtime: typescript` or `runtime: python` in `tools/<name>/tool.yml`.

Full docs live at `https://docs.dari.dev`.
The public CLI source lives in [`mupt-ai/dari-cli`](https://github.com/mupt-ai/dari-cli).

Minimal checked-in example repos live in [`examples/`](examples/) and cover the
current supported publish flow.

## How Dari works

1. Add `dari.yml` at the repo root.
2. Run `dari deploy` from a local checkout or CI workspace.
3. The CLI uploads a source snapshot and normalized manifest payload.
4. The control plane publishes a new agent version.
5. Clients create a session from the agent's stable URL.
6. Clients send text, file, and image inputs into that session.
7. The control-plane harness coordinates the run and uses a sandbox when execution is needed.
8. Outputs, logs, and status are attached to the session and its messages.

## Core resources

Dari exposes four main public resources:

- `Agent`: a control-plane agent with a stable URL and versioned releases
- `Session`: a durable conversation or task instance created from an agent
- `Message`: one multimodal input appended to a session
- `File`: an uploaded asset used by session and message flows

Sessions use the agent version that was active when the session was created. Publishing a new version affects future sessions, not the ones already in progress.

## Quickstart

Create `dari.yml` at the repo root:

```yaml
name: support-agent
harness: pi

instructions:
  system: prompts/system.md

runtime:
  dockerfile: Dockerfile

llm:
  model: gpt-5.4
  base_url: https://api.openai.com/v1
  api_key_secret: OPENAI_API_KEY

tools:
  - name: repo_search
    path: tools/repo_search
    kind: main
  - name: sandbox.exec
    kind: ephemeral

secrets:
  - INTERNAL_API_TOKEN

env:
  APP_ENV: production
```

Use `instructions.system` for the agent-project system prompt. The manifest does
not support a top-level `prompt` field. On publish, Dari reads the referenced
file, freezes its contents into the version, and appends that content after the
platform's built-in Agent Host prompt at runtime.

Add a repo-root `Dockerfile` and at least one custom tool under `tools/<name>/`:

```yaml
# tools/repo_search/tool.yml
name: repo_search
description: Search the checked-out repository for matching content.
input_schema: input.schema.json
runtime: typescript
handler: handler.ts:main
retries: 3
timeout_seconds: 20
```

Log in from the CLI:

```bash
dari auth login
```

The CLI opens a browser for sign-in, bootstraps a personal org on first
login, and caches a managed org API key for the current org.

Before this works in a deployed environment, enable Google login in Supabase,
register the Supabase OAuth callback URL in Google Cloud, and allow the local
CLI callback URLs in Supabase redirect settings.

Store runtime credentials for the current org:

```bash
dari credentials add OPENAI_API_KEY
dari credentials list
```

The credential name should match `llm.api_key_secret` from `dari.yml`.

Create or switch orgs from the CLI when you need a different ownership
boundary:

```bash
dari org list
dari org create team-blue
dari org switch team-blue
```

Validate the manifest locally:

```bash
dari manifest validate .
```

Publish the repo:

```bash
dari deploy .
```

On the first publish, `dari deploy .` creates the agent and its initial active version. Later publishes for the same agent create a new version behind the same stable agent URL.

For direct API calls or CI, create a manual org API key from the CLI and store
the returned `api_key` securely:

```bash
dari api-keys create --name ci
```

Create a session:

```bash
curl -X POST https://api.dari.dev/v1/agents/agt_123/sessions \
  -H "Authorization: Bearer $DARI_API_KEY" \
  -H "Content-Type: application/json"
```

If you want a bucket-backed workspace mounted into `/workspace/customer`, create
the session with a `storage_binding_id`.

Upload a file:

```bash
curl -X POST https://api.dari.dev/v1/files \
  -H "Authorization: Bearer $DARI_API_KEY" \
  -F "file=@ticket.txt"
```

Send a user message event:

```bash
curl -X POST https://api.dari.dev/v1/sessions/sess_123/events \
  -H "Authorization: Bearer $DARI_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "events": [
      {
        "type": "user.message",
        "content": [
          { "type": "text", "text": "Summarize this ticket and draft a reply." },
          { "type": "file", "file_id": "file_456" }
        ],
        "metadata": {
          "ticket_id": "T-1042"
        }
      }
    ]
  }'
```

## Session model

Sessions are durable and remain addressable by the same `session_id` across multiple messages.
The session record exposes session-level lifecycle state like `idle` and `running`
in addition to the latest message summary.

Human CLI flows use browser login plus a selected current org. Public `/v1`
control-plane routes continue to use org API keys.

## Message model

Each message is one turn appended to a session, but the public write surface is
session events. Clients submit work with `POST /v1/sessions/{session_id}/events`
using `user.message`, then use the derived message resources as a read model.

After event submission, use `GET /v1/sessions/{session_id}/events` or
`GET /v1/sessions/{session_id}/stream` to observe the session-wide event log.
Use `GET /v1/sessions/{session_id}/messages` and
`GET /v1/sessions/{session_id}/messages/{message_id}` for per-message state, and
`GET /v1/sessions/{session_id}/messages/{message_id}/events` to follow live logs
and output for a specific turn.

Use `message.status` events to track the progress of a specific turn.

Message statuses include:

- `queued`
- `running`
- `completed`
- `failed`

## Files, logs, and retries

Dari manages runtime concerns that normally require extra infrastructure:

- Secrets are stored in the platform and injected at execution time
- Logs are attached to session activity for inspection and debugging
- The harness executes against a session workspace in the sandbox environment
- Files written by the runtime can remain attached to the session lifecycle over time
- Optional bucket-backed workspace mounts can expose a customer-approved GCS session prefix inside the session workspace today. S3 is not available yet.
- Custom tool retry policy is declared in `tools/<name>/tool.yml` and applied by the platform

For GCS on E2B, Dari stores a customer-managed GCP service account JSON key as
an org credential, references it from a storage binding, and mounts the derived
session prefix with `gcsfuse`.

Declare secret names in `dari.yml` and upload their values separately through
the CLI or management API. The manifest never carries secret values.

## Repository

This repository is the planning and implementation home for the Dari platform.
It contains the control-plane and worker service code (`services/api` and
`services/worker`), shared libraries under `libs/`, and the Terraform
configuration under
[`terraform/`](terraform/). The public `dari` CLI is maintained separately in
[`mupt-ai/dari-cli`](https://github.com/mupt-ai/dari-cli). Planning and
implementation tracking live in Linear.

## Local quality checks

Install the repo hooks after syncing dev dependencies:

```bash
uv sync --group dev --frozen
uv run pre-commit install
```

Run the shared-library checks from the repo root:

```bash
uv run pytest tests
```

The CLI has its own repository, test suite, and release flow. Run CLI checks
from [`mupt-ai/dari-cli`](https://github.com/mupt-ai/dari-cli), not from this
monorepo.

You need to run `uv run pre-commit install` in each local checkout or git
worktree where you plan to commit or push. Without it, the local `pre-commit`
and `pre-push` guardrails will not run.

This repository configures `pre-commit install` to install both `pre-commit` and
`pre-push` hooks, so `git push` runs the configured checks locally before the
push is sent. CI in GitHub Actions still remains the merge gate.

The `pre-push` hook also runs the same API Ruff command used by the deploy
workflow, via `scripts/check_api_lint.sh`, so deploy-only lint failures should
surface locally before push.

GitHub Actions now uses three canonical workflows:

- `PR Checks` runs on PR open, sync, reopen, and ready-for-review. It runs the
  shared predeploy test suite and, when Terraform or workflow files changed,
  renders Terraform plans for both `dev` and `prod`.
- `Deploy Dev` runs on pushes to `main` for deploy-relevant changes. It executes
  the full environment sequence: tests, Terraform apply, DB migrations, deploy,
  and verification.
- `Deploy Prod` runs when a non-draft, non-prerelease GitHub release is
  published for a tag that points at a commit already on `main`. It runs the
  same full deploy sequence against `prod`.

The shared predeploy test suite used by both `PR Checks` and the deploy
workflows is available locally as:

```bash
bash scripts/run_predeploy_checks.sh
```

The root package only installs the shared `agent_host.*` libraries.
