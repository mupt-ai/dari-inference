# Agent Host Implementation Plan

## Summary

Agent Host is a hosted platform for deploying and operating long-running agent repos. It starts with Python support for Claude Agent SDK and OpenAI Agents SDK.

The core product promise:

- Run the `dari` CLI against a repo checkout
- Deploy it once with a repo-root manifest
- Get a stable deployment alias URL
- Create durable sessions backed by Temporal
- Send multimodal messages into those sessions
- Run each message execution in an isolated E2B sandbox
- Manage secrets, logs, filesystem access, and retries

This document defines the initial implementation shape so engineering can start building without reopening core product decisions.

## Product Decisions

- Product name: `Agent Host`
- CLI name: `dari`
- External doc: `README.md`
- Internal implementation doc: `PLAN.md`
- Deployment model: hosted control plane
- Source flow: CLI-uploaded source snapshot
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
- CI bridge in v1: GitHub Actions calling `dari deploy`
- Native Git provider integration: deferred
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

- Represents a hosted agent definition built from an uploaded source snapshot
- Has one stable alias URL and many revisions
- Alias URL always points to the active revision

`Session`

- Represents one durable conversation or workflow instance created from a deployment
- Is pinned to the deployment revision active at session creation time
- Stores canonical session state, message history, and a user-facing filesystem workspace
- Is backed by durable platform state and Temporal execution while active

`Message`

- Represents one multimodal user input appended to a session
- Accepts typed parts such as text, file references, and image references
- Produces output, logs, file-change metadata, and attempt metadata

`File`

- Represents an uploaded asset that can later be referenced in a message part
- Is not tied to a single SDK provider

`Execution`

- Represents the internal processing unit for a message attempt
- Is backed by Temporal workflow execution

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
- `GET /v1/sessions/{session_id}/files`
- `POST /v1/sessions/{session_id}/files`
- `GET /v1/sessions/{session_id}/files/content`
- `GET /v1/messages/{message_id}/files`

Browser-specific APIs can be added after the core deploy-and-message path exists.

## System Architecture

### Control Plane

Responsibilities:

- API authentication and authorization
- Deployment CRUD
- Source upload metadata
- Revision tracking
- Session creation and retrieval
- Message creation and status retrieval
- File upload metadata
- Session filesystem metadata and path-based access
- Per-message file diff metadata
- Secret management
- Log metadata

### Dari CLI

Responsibilities:

- Read `agent-host.yaml` from the repo root
- Validate and package a source snapshot from a local checkout or CI workspace
- Upload source and deployment parameters to the control plane
- Support manual deploy and redeploy flows
- Provide a stable interface that can be invoked directly by developers or from CI

### Build and Revision Pipeline

Responsibilities:

- Accept an uploaded source snapshot
- Parse and validate `agent-host.yaml`
- Produce an immutable deployment revision
- Prepare runtime metadata for execution workers

The first implementation can keep the build step lightweight if the selected SDK path only requires source packaging plus runtime metadata.

### CI Integration

Responsibilities:

- Run `dari deploy` inside GitHub Actions or another CI system
- Inject platform API keys through CI-managed secrets
- Keep CI-triggered deploys on the same backend path as local CLI deploys
- Avoid introducing a separate source ingestion path for Git-hosted repos in v1

### Temporal Workflows

Temporal is the source of truth for durable session execution state.

Workflow responsibilities:

- Create and persist session state
- Accept message requests
- Persist message execution lifecycle
- Persist per-message file change metadata
- Coordinate retries
- Dispatch sandbox execution
- Capture terminal message status

Session durability and workflow lifetime are intentionally different:

- `session_id` is the durable public handle
- Session state must be persisted in the platform database, not only in workflow memory
- A Temporal workflow may own a session while it is active, then close after idle timeout or explicit completion
- Long-lived active sessions should use `ContinueAsNew` to keep event history bounded
- A later message for an idle session can start or resume Temporal execution for the same `session_id`

Suggested initial statuses:

- Session:
  - `active`
  - `idle`
  - `completed`
  - `failed`
  - `expired`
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
- Materialize uploaded files into the session filesystem
- Serve filesystem reads and writes by path
- Capture per-message filesystem diffs
- Stream logs back to the platform

Sandbox policy assumptions:

- The sandbox filesystem is the working copy for a session while execution is active
- The platform exposes a session-level filesystem view and per-message file diffs regardless of the exact sandbox lifecycle
- The user-facing file model is files-by-path in the session workspace, not artifact promotion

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
- Treat browser downloads and other browser-created files as normal session filesystem output

## Implementation Phases

### Phase 1: Deploy + Message Core

Deliver:

- `dari` CLI deploys from a local checkout or CI workspace
- A reference GitHub Actions workflow that runs `dari deploy`
- Manifest parsing and validation
- Source snapshot upload
- Revision creation
- Stable deployment alias URL
- Session creation
- Multimodal message creation
- File upload support for message attachments
- Session filesystem browsing and path-based downloads
- Per-message file change tracking
- Polling-based session and message status retrieval
- Temporal-backed durable session execution
- E2B sandbox execution per message attempt
- OpenAI Agents SDK adapter
- Claude Agent SDK adapter
- Secret injection
- Log capture
- Manifest-configured retries

Out of scope for this phase:

- Native GitHub App integration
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

- Native Git provider integrations
- Commit- and PR-aware deployment metadata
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
- CI-triggered redeploy is opt-in

### Source Behavior

- The CLI uploads a source snapshot for each deploy or redeploy
- A deployment revision is built from that uploaded snapshot, not from a mutable branch reference
- The backend may record optional source metadata such as commit SHA when the CLI runs in CI
- Native Git provider integrations should compile down to the same immutable revision input model

### Session Behavior

- A session is tied to one deployment revision at creation time
- A session continues to target that pinned revision even if the deployment is redeployed later
- The platform stores canonical session state and message history
- A session remains addressable by the same `session_id` even if Temporal closes and later restarts workflow execution for it
- Session status reflects usability, not only whether a workflow is currently open

### Message Behavior

- A message is appended to one session
- A message may have multiple attempts according to retry policy
- Message input supports typed parts, including text, file references, and image references
- Final outputs should be stored as structured message output when possible
- Each message should record which files were created, modified, or deleted during execution
- Message status is the primary signal for whether a turn is done

### Retry Behavior

- Retry policy comes from the manifest
- Temporal owns retry execution
- Message records should expose current attempt and terminal failure information

### Workflow Lifecycle Behavior

- Active sessions may be owned by an open Temporal workflow
- Idle sessions should not require an always-open workflow
- Idle timeout or retention policy may transition a session to `expired`
- Explicit close transitions a session to `completed`
- Long-running active sessions should rotate with `ContinueAsNew`

### Secrets Behavior

- Secret values never live in repo config
- Manifest references only the secret names
- Secrets are resolved by the platform and injected at runtime

### File Behavior

- Files are uploaded before message submission and referenced by `file_id`
- File references are provider-neutral
- Images are represented as file-backed message parts, not a separate upload API
- Sessions expose a filesystem view that clients can browse by path
- Files can be written into a session workspace independently of sending a new message
- Message records expose file diffs so clients can see what changed during one turn
- The user-facing file model is the session filesystem rather than a separate artifact hierarchy

## Initial Acceptance Criteria

### README Acceptance

- A developer can understand what Agent Host is in under five minutes
- The README clearly separates current scope from planned scope
- The README includes one manifest example and one session/message API example

### Platform Acceptance

1. A Python OpenAI Agents repo can be deployed with `dari` from a local checkout and used to create a durable session through a stable deployment alias.
2. A Python Claude Agent SDK repo can be deployed with `dari` from a local checkout and invoked through the same public session/message model.
3. A second message sent to the same session continues the same durable conversation state.
4. A message can include uploaded file and image references.
5. A failing message retries according to manifest policy and exposes attempt count.
6. Logs, session files, and per-message file diffs are available after sandbox completion.
7. Redeploying a source snapshot does not change the deployment alias URL.
8. A session created before redeploy remains pinned to its original revision.
9. Running `dari deploy` from GitHub Actions on push creates a new revision through the same deploy path as local CLI usage.
10. An idle session remains resumable by `session_id` even if the prior Temporal workflow execution has already closed.

## Open Items Intentionally Deferred

- Exact database schema
- Exact durable file storage backend
- Exact log storage backend
- Exact environment variable name used for Hyperbrowser CDP URL
- UI design for deployment, session, and message operations
- Native Git provider integration contract

These are implementation details that can be decided during build-out without changing the product surface defined here.
