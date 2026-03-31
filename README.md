# Agent Host

Agent Host is a hosted durable execution platform for long-running agents.

You connect an agent repo, deploy it once, and get:

- A stable URL to send messages or jobs to
- Durable execution for long-running work
- Isolated execution inside an E2B sandbox
- Managed secrets, logs, artifacts, and retries

V1 is focused on Python repos built with:

- Claude Agent SDK
- OpenAI Agents SDK

## Why

Running agents in production usually means stitching together several systems:

- Source control and deploys
- Durable orchestration
- Sandboxed execution
- Secrets and runtime config
- Logs and artifacts
- Human approval steps
- Browser infrastructure

Agent Host combines those into one hosted control plane.

Temporal provides durable workflow orchestration. E2B provides isolated execution sandboxes. Approval checkpoints and browser-backed runs are planned extensions of the core deploy-and-run path.

## Core Model

Agent Host has two primary resources:

- `Deployment`: a hosted revisioned agent with a stable alias URL
- `Run`: one immutable execution of a deployment

The stable alias URL does not change across redeploys. New revisions can be rolled out behind the same deployment alias.

## How It Works

1. Connect a GitHub repo and choose a branch.
2. Add an [`agent-host.yaml`](#agent-hostyaml) manifest at the repo root.
3. Create a deployment.
4. Agent Host builds a deployment revision from that repo state.
5. Clients invoke the deployment's stable URL.
6. Temporal tracks workflow state and retries.
7. Each run executes inside an isolated E2B sandbox.
8. Logs, artifacts, and final outputs are stored on the run record.

## `agent-host.yaml`

Each deployable repo declares its runtime contract in a single manifest.

The `browser` section is included now so repos can declare intent early, even though browser provisioning lands after the initial deploy-and-run release.

```yaml
name: support-agent
sdk: openai-agents
entrypoint: agent.py:agent

runtime:
  python_version: "3.11"
  timeout_seconds: 1800

retries:
  max_attempts: 3

secrets:
  - OPENAI_API_KEY
  - INTERNAL_API_TOKEN

browser:
  enabled: true
  provider: hyperbrowser

env:
  APP_ENV: production
```

### Manifest fields

- `name`: human-readable deployment name
- `sdk`: one of `openai-agents` or `claude-agent-sdk`
- `entrypoint`: SDK-specific Python entrypoint exported by the repo
- `runtime`: sandbox runtime settings
- `retries`: default retry policy for runs managed by Temporal
- `secrets`: platform-managed secret names to inject at runtime
- `browser`: optional browser requirement
- `env`: non-secret environment variables

## Deployment Flow

The first release assumes a hosted workflow:

- Connect a GitHub repo
- Deploy from a selected branch
- Trigger redeploys manually by default
- Optionally enable webhook-based auto-redeploy on push

Each deploy creates a new revision. The deployment alias continues pointing at the active revision.

## API Shape

The API is framework-neutral even though the runtime adapters are SDK-specific.

Illustrative endpoints:

```text
POST   /v1/deployments
GET    /v1/deployments/{deployment_id}
POST   /v1/deployments/{deployment_id}/redeploy
POST   /v1/deployments/{deployment_id}/runs
GET    /v1/runs/{run_id}
GET    /v1/runs/{run_id}/logs
GET    /v1/runs/{run_id}/artifacts
```

Authentication is via platform API keys.

## Example: Create a Run

```bash
curl -X POST https://api.agent-host.dev/v1/deployments/dep_123/runs \
  -H "Authorization: Bearer $AGENT_HOST_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "input": {
      "message": "Summarize the customer ticket and draft a reply."
    },
    "metadata": {
      "ticket_id": "T-1042"
    }
  }'
```

Example response:

```json
{
  "id": "run_123",
  "deployment_id": "dep_123",
  "status": "running",
  "result": null,
  "artifacts": [],
  "created_at": "2026-03-31T18:40:00Z"
}
```

Example completed run:

```json
{
  "id": "run_123",
  "deployment_id": "dep_123",
  "status": "succeeded",
  "result": {
    "message": "Here is a draft response for the customer..."
  },
  "artifacts": [
    {
      "id": "art_456",
      "name": "reply.md",
      "content_type": "text/markdown"
    }
  ],
  "attempt": 1,
  "created_at": "2026-03-31T18:40:00Z",
  "completed_at": "2026-03-31T18:40:12Z"
}
```

## Durable Execution

Runs are designed for work that may outlive a single request/response cycle.

Temporal is responsible for:

- Tracking run lifecycle state
- Persisting workflow progress
- Managing retries
- Later, supporting pause and resume flows for approvals

The E2B sandbox is ephemeral. Any output that must survive the sandbox lifecycle should be captured as:

- Run result data
- Uploaded artifacts
- Platform logs

## Secrets, Logs, and Artifacts

Agent Host manages runtime concerns that typically require extra infrastructure:

- Secrets are stored in the platform and injected into the sandbox at run time
- Logs are attached to the run record for inspection and debugging
- Artifacts are promoted out of the sandbox and associated with the run

## Planned Browser Support

Browser access is opt-in and declared in `agent-host.yaml`, but it is not part of the first deploy-and-run milestone.

When this phase lands:

- Agent Host provisions a Hyperbrowser session
- The sandbox receives the browser connection details as an environment variable
- The agent can use that browser from inside E2B
- Browser-derived outputs can be captured in logs and artifacts

## Scope for V1

Included in the initial build:

- Hosted control plane
- GitHub repo connection and deploys
- Python support
- Claude Agent SDK support
- OpenAI Agents SDK support
- Stable deployment alias URLs
- Run creation and polling
- Temporal-managed retries
- Managed secrets, logs, and artifacts

Planned after the core deploy-and-run path:

- Approval checkpoints with pause/resume APIs
- Hyperbrowser-backed browser provisioning
- Webhooks for run lifecycle events
- Additional languages and runtimes
- Richer dashboard and operational tooling

## Status

This repository is currently the planning and implementation home for Agent Host. See [PLAN.md](/Users/avyayvaradarajan/code/Mupt/core-dari-work/agent-host/PLAN.md) for the internal implementation plan.
