# Agent Host

Agent Host is a hosted durable execution platform for long-running agents.

You point the `dari` CLI at an agent repo, deploy it once, and get:

- A stable deployment endpoint for creating and resuming agent sessions
- Durable execution for long-running conversations and workflows
- Isolated execution inside an E2B sandbox
- Managed secrets, logs, filesystem access, and retries

V1 is focused on Python repos built with:

- Claude Agent SDK
- OpenAI Agents SDK

## Why

Running agents in production usually means stitching together several systems:

- Source control and deploys
- Durable orchestration
- Sandboxed execution
- Secrets and runtime config
- Logs and file handling
- Browser infrastructure

Agent Host combines those into one hosted control plane.

Temporal provides durable workflow orchestration. E2B provides isolated execution sandboxes. Browser-backed sessions are a planned extension of the core deploy-and-message path.

## Core Model

Agent Host has three primary resources:

- `Deployment`: a hosted revisioned agent with a stable alias URL
- `Session`: a durable conversation or workflow instance created from a deployment
- `Message`: one multimodal input appended to a session

Each session also exposes a filesystem-backed workspace. Clients can upload files into that workspace, browse it by path, and inspect which files changed during each message.

The stable alias URL does not change across redeploys. New revisions can be rolled out behind the same deployment alias.

Each session is pinned to the deployment revision that was active when the session was created. Redeploying does not change the behavior of sessions already in progress.

## How It Works

1. Add an [`agent-host.yaml`](#agent-hostyaml) manifest at the repo root.
2. Run `dari deploy` from a local checkout or CI workspace.
3. `dari` uploads a source snapshot and deployment config to Agent Host.
4. Agent Host builds an immutable deployment revision from that uploaded source.
5. Clients create a session against the deployment's stable endpoint.
6. Clients send messages, files, and images into that session, and can also add files to the session workspace over time.
7. Temporal tracks session state, message execution, and retries.
8. Each message execution runs inside an isolated E2B sandbox.
9. Logs, filesystem changes, and outputs are stored against the session and its messages.

## `agent-host.yaml`

Each deployable repo declares its runtime contract in a single manifest.

The `browser` section is included now so repos can declare intent early, even though browser provisioning lands after the initial deploy-and-message release.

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
- `retries`: default retry policy for session message execution managed by Temporal
- `secrets`: platform-managed secret names to inject at runtime
- `browser`: optional browser requirement
- `env`: non-secret environment variables

## Deployment Flow

The first release assumes a CLI-first workflow:

- Deploy from a local checkout or CI workspace with `dari`
- Trigger redeploys manually by default
- Optionally run the same CLI in GitHub Actions on push
- Keep the backend revision pipeline source-provider agnostic so native Git integrations can land later

Each deploy creates a new revision. The deployment alias continues pointing at the active revision.

## CLI Deploy

The initial developer interface is the `dari` CLI.

Example:

```bash
dari deploy .
```

The CLI is responsible for:

- Reading and validating `agent-host.yaml`
- Packaging the repo contents as a source snapshot
- Uploading that snapshot to Agent Host
- Creating a deployment or redeploying an existing one

This same command can run locally or inside CI. A GitHub Actions integration can be a thin wrapper around `dari deploy`, rather than a separate deployment path.

Example GitHub Actions workflow:

```yaml
name: Deploy Agent

on:
  push:
    branches:
      - main
  workflow_dispatch:

jobs:
  deploy:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.11"
      - run: pip install dari
      - run: dari deploy .
        env:
          AGENT_HOST_API_KEY: ${{ secrets.AGENT_HOST_API_KEY }}
```

## API Shape

The API is framework-neutral even though the runtime adapters are SDK-specific.

Illustrative endpoints:

```text
POST   /v1/deployments
GET    /v1/deployments/{deployment_id}
POST   /v1/deployments/{deployment_id}/redeploy
POST   /v1/deployments/{deployment_id}/sessions
GET    /v1/sessions/{session_id}
POST   /v1/sessions/{session_id}/messages
GET    /v1/sessions/{session_id}/messages
POST   /v1/files
GET    /v1/sessions/{session_id}/files
POST   /v1/sessions/{session_id}/files
GET    /v1/sessions/{session_id}/files/content
GET    /v1/messages/{message_id}/files
```

Authentication is via platform API keys.

## Example: Create a Session

```bash
curl -X POST https://api.agent-host.dev/v1/deployments/dep_123/sessions \
  -H "Authorization: Bearer $AGENT_HOST_API_KEY" \
  -H "Content-Type: application/json"
```

Example response:

```json
{
  "id": "sess_123",
  "deployment_id": "dep_123",
  "status": "idle",
  "revision_id": "rev_9",
  "last_message_id": null,
  "last_message_status": null,
  "created_at": "2026-03-31T18:40:00Z"
}
```

Upload supporting files:

```bash
curl -X POST https://api.agent-host.dev/v1/files \
  -H "Authorization: Bearer $AGENT_HOST_API_KEY" \
  -F "file=@ticket.txt"
```

Send a multimodal message to the session:

```bash
curl -X POST https://api.agent-host.dev/v1/sessions/sess_123/messages \
  -H "Authorization: Bearer $AGENT_HOST_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "parts": [
      { "type": "text", "text": "Summarize this ticket and draft a reply." },
      { "type": "file", "file_id": "file_456" },
      { "type": "image", "file_id": "file_789" }
    ],
    "metadata": {
      "ticket_id": "T-1042"
    }
  }'
```

Example session message response:

```json
{
  "id": "msg_123",
  "session_id": "sess_123",
  "status": "completed",
  "output": {
    "parts": [
      {
        "type": "text",
        "text": "Here is a draft response for the customer..."
      }
    ]
  },
  "files_changed": [
    {
      "path": "/output/reply.md",
      "change": "created",
      "size_bytes": 3274
    }
  ],
  "attempt": 1,
  "created_at": "2026-03-31T18:40:00Z",
  "completed_at": "2026-03-31T18:40:12Z"
}
```

Inspect the current session filesystem:

```bash
curl "https://api.agent-host.dev/v1/sessions/sess_123/files?path=/output" \
  -H "Authorization: Bearer $AGENT_HOST_API_KEY"
```

Example response:

```json
{
  "path": "/output",
  "entries": [
    {
      "path": "/output/reply.md",
      "type": "file",
      "size_bytes": 3274
    }
  ]
}
```

Inspect files changed by one message:

```bash
curl "https://api.agent-host.dev/v1/messages/msg_123/files" \
  -H "Authorization: Bearer $AGENT_HOST_API_KEY"
```

## Durable Execution

Sessions are designed for work that may outlive a single request/response cycle.

Message completion and session lifetime are separate:

- Check `message.status` to know whether a specific turn is done
- Check `session.status` to know whether the session is still usable

Recommended session statuses:

- `active`: currently processing a message
- `idle`: waiting for the next message
- `completed`: explicitly closed
- `failed`: unrecoverable session-level failure
- `expired`: closed after idle timeout or retention policy

Temporal is responsible for:

- Tracking session lifecycle state
- Persisting message execution progress
- Managing retries

Temporal workflows do not need to stay open forever:

- Session state lives in the platform, not only in workflow memory
- A workflow can stay open while a session is active
- A workflow should use `ContinueAsNew` to cap event history for long-lived sessions
- A workflow can close when a session is idle long enough, explicitly completed, or expired
- A later message can resume processing for the same `session_id` without changing the public session handle

The underlying sandbox implementation may be paused, replaced, or recycled over time. The user-facing file model is the session filesystem: clients browse files by path and inspect per-message file diffs through the platform API.

## Secrets, Logs, and Files

Agent Host manages runtime concerns that typically require extra infrastructure:

- Secrets are stored in the platform and injected into the sandbox at execution time
- Logs are attached to session activity for inspection and debugging
- Files can be uploaded into a session workspace and downloaded later by path
- Each message records which files were created, modified, or deleted

## Planned Browser Support

Browser access is opt-in and declared in `agent-host.yaml`, but it is not part of the first deploy-and-message milestone.

When this phase lands:

- Agent Host provisions a Hyperbrowser session
- The sandbox receives the browser connection details as an environment variable
- The agent can use that browser from inside E2B
- Browser downloads and other browser-created files appear in the session filesystem like any other file output

## Scope for V1

Included in the initial build:

- Hosted control plane
- `dari` CLI deploys from a local checkout or CI workspace
- A reference GitHub Actions workflow that runs `dari deploy`
- Python support
- Claude Agent SDK support
- OpenAI Agents SDK support
- Stable deployment alias URLs
- Session creation and polling
- Multimodal session messages with file and image attachments
- Session filesystem browsing and path-based downloads
- Per-message file change tracking
- Temporal-managed retries
- Managed secrets, logs, and session files

Planned after the core deploy-and-message path:

- Native Git provider integrations
- Hyperbrowser-backed browser provisioning
- Webhooks for session lifecycle events
- Additional languages and runtimes
- Richer dashboard and operational tooling

## Status

This repository is currently the planning and implementation home for Agent Host. See [PLAN.md](/Users/benhong/dev/agent-host/PLAN.md) for the internal implementation plan.
