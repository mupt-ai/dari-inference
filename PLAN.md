# Agent Host Implementation Plan

## Summary

Agent Host is a hosted platform for deploying and operating long-running agent repos. It starts with Python support for Claude Agent SDK and OpenAI Agents SDK.

The core product promise:

- Connect a GitHub repo
- Deploy it once with a repo-root manifest
- Get a stable deployment alias URL
- Create durable sessions backed by Temporal
- Send multimodal messages into those sessions
- Run each message execution in an isolated E2B sandbox
- Manage secrets, logs, artifacts, and retries

This document defines the initial implementation shape so engineering can start building without reopening core product decisions.

## Product Decisions

- Product name: `Agent Host`
- External doc: `README.md`
- Internal implementation doc: `PLAN.md`
- Deployment model: hosted control plane
- Source flow: GitHub repo connection
- Runtime support in v1: Python
- SDKs in v1:
  - Claude Agent SDK
  - OpenAI Agents SDK
- Execution substrate: E2B
- Durable orchestration: Temporal
- Public API model:
  - `deployments`
  - `sessions`
  - `messages`
  - `files`
- Authentication: platform API keys
- Async visibility: polling in v1
- Auto-redeploy: opt-in via webhook
- Retry ownership: platform-managed, configured in manifest

## Public Interfaces

### Manifest

The repo-root manifest is `agent-host.yaml`.

Initial required fields:

- `name`
- `sdk`
- `entrypoint`

Initial supported sections:

- `runtime`
- `retries`
- `secrets`
- `browser`
- `env`

Initial semantics:

- `sdk` selects the adapter layer
- `entrypoint` identifies the Python object to invoke
- `secrets` references platform-managed secret names, not inline values
- `browser.enabled: true` requests browser provisioning through Hyperbrowser
- Browser connection details are injected into the E2B sandbox as an environment variable

### Resources

`Deployment`

- Represents a hosted agent definition built from a connected repo
- Has one stable alias URL and many revisions
- Alias URL always points to the active revision

`Session`

- Represents one durable conversation or workflow instance created from a deployment
- Is pinned to the deployment revision active at session creation time
- Stores canonical session state and message history
- Is backed by a Temporal workflow

`Message`

- Represents one multimodal user input appended to a session
- Accepts typed parts such as text, file references, and image references
- Produces output, logs, artifacts, and attempt metadata

`File`

- Represents an uploaded asset that can later be referenced in a message part
- Is not tied to a single SDK provider

`Execution`

- Represents the internal processing unit for a message attempt
- Is backed by a Temporal workflow

### Initial API Surface

The first implementation should center on:

- `POST /v1/deployments`
- `GET /v1/deployments/{deployment_id}`
- `POST /v1/deployments/{deployment_id}/redeploy`
- `POST /v1/deployments/{deployment_id}/sessions`
- `GET /v1/sessions/{session_id}`
- `POST /v1/sessions/{session_id}/messages`
- `GET /v1/sessions/{session_id}/messages`
- `POST /v1/files`

Browser-specific APIs can be added after the core deploy-and-message path exists.

## System Architecture

### Control Plane

Responsibilities:

- API authentication and authorization
- Deployment CRUD
- Repo connection metadata
- Revision tracking
- Session creation and retrieval
- Message creation and status retrieval
- File upload metadata
- Secret management
- Artifact and log metadata

### GitHub Integration

Responsibilities:

- Connect repo and branch
- Resolve source for deployment revisions
- Support manual redeploy
- Support opt-in webhook-triggered redeploy on push

### Build and Revision Pipeline

Responsibilities:

- Fetch repo contents for a specific commit
- Parse and validate `agent-host.yaml`
- Produce an immutable deployment revision
- Prepare runtime metadata for execution workers

The first implementation can keep the build step lightweight if the selected SDK path only requires source packaging plus runtime metadata.

### Temporal Workflows

Temporal is the source of truth for durable session execution state.

Workflow responsibilities:

- Create and persist session state
- Accept message requests
- Persist message execution lifecycle
- Coordinate retries
- Dispatch sandbox execution
- Capture terminal message status

Suggested initial statuses:

- Session:
  - `active`
  - `completed`
  - `failed`
- Message:
  - `queued`
  - `running`
  - `completed`
  - `failed`

### E2B Execution Layer

Responsibilities:

- Launch isolated sandbox per message attempt
- Inject deployment env and secret material
- Invoke the selected SDK adapter
- Stream logs back to the platform
- Export artifacts before sandbox teardown

Sandbox policy assumptions:

- Sandboxes are ephemeral
- Persistent state must be promoted to session state, message output, or artifacts
- The durable session lives in the platform and Temporal, not in a long-lived sandbox

### SDK Adapters

Two adapter implementations are needed first:

- Claude Agent SDK adapter
- OpenAI Agents SDK adapter

Responsibilities:

- Normalize invocation into a framework-neutral session and message contract
- Translate typed message parts into SDK-specific execution calls
- Normalize final output into the platform message record

The platform should not expose separate public APIs per provider.

### Browser Provisioning

This is post-MVP but should be designed now to avoid interface churn.

When `browser.enabled` is set:

- Provision a Hyperbrowser session before sandbox execution
- Inject the CDP URL into the sandbox environment
- Let the adapter/runtime consume that value
- Capture browser-derived outputs through normal logs and artifacts

## Implementation Phases

### Phase 1: Deploy + Message Core

Deliver:

- GitHub repo connection
- Deployment creation from repo + branch
- Manifest parsing and validation
- Revision creation
- Stable deployment alias URL
- Session creation
- Multimodal message creation
- File upload support for message attachments
- Polling-based session and message status retrieval
- Temporal-backed durable session execution
- E2B sandbox execution per message attempt
- OpenAI Agents SDK adapter
- Claude Agent SDK adapter
- Secret injection
- Log capture
- Artifact capture
- Manifest-configured retries

Out of scope for this phase:

- Hyperbrowser provisioning
- Webhooks
- UI-heavy operations
- Non-Python runtimes

### Phase 2: Browser Provisioning

Deliver:

- Manifest-driven Hyperbrowser provisioning
- Browser connection env injection into E2B
- Failure handling for browser setup errors

### Phase 3: Platform Expansion

Potential follow-ons:

- Webhook notifications
- Richer operational dashboard
- Additional languages
- More SDK/runtime support
- Stronger deployment controls and rollout options

## Data and Behavior Contracts

### Deployment Behavior

- A deployment is identified independently from its revisions
- A redeploy creates a new immutable revision
- The stable alias URL remains constant across revisions
- Manual redeploy is default behavior
- Auto-redeploy is opt-in

### Session Behavior

- A session is tied to one deployment revision at creation time
- A session continues to target that pinned revision even if the deployment is redeployed later
- The platform stores canonical session state and message history

### Message Behavior

- A message is appended to one session
- A message may have multiple attempts according to retry policy
- Message input supports typed parts, including text, file references, and image references
- Final outputs should be stored as structured message output when possible
- Files produced during execution should be exported as artifacts if they must persist

### Retry Behavior

- Retry policy comes from the manifest
- Temporal owns retry execution
- Message records should expose current attempt and terminal failure information

### Secrets Behavior

- Secret values never live in repo config
- Manifest references only the secret names
- Secrets are resolved by the platform and injected at runtime

### File Behavior

- Files are uploaded before message submission and referenced by `file_id`
- File references are provider-neutral
- Images are represented as file-backed message parts, not a separate upload API

## Initial Acceptance Criteria

### README Acceptance

- A developer can understand what Agent Host is in under five minutes
- The README clearly separates current scope from planned scope
- The README includes one manifest example and one session/message API example

### Platform Acceptance

1. A Python OpenAI Agents repo can be deployed from GitHub and used to create a durable session through a stable deployment alias.
2. A Python Claude Agent SDK repo can be deployed from GitHub and invoked through the same public session/message model.
3. A second message sent to the same session continues the same durable conversation state.
4. A message can include uploaded file and image references.
5. A failing message retries according to manifest policy and exposes attempt count.
6. Logs and artifacts are available after sandbox completion.
7. Redeploying a repo revision does not change the deployment alias URL.
8. A session created before redeploy remains pinned to its original revision.
9. Enabling auto-redeploy causes a push on the tracked branch to create a new revision.

## Open Items Intentionally Deferred

- Exact database schema
- Exact artifact storage backend
- Exact log storage backend
- Exact environment variable name used for Hyperbrowser CDP URL
- UI design for deployment, session, and message operations
- Webhook payload contract

These are implementation details that can be decided during build-out without changing the product surface defined here.
