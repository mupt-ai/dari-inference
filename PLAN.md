# Dari Implementation Plan

## Summary

Dari is a hosted platform for deploying and operating long-running agent repos. It starts with Python and TypeScript support for Claude Agent SDK, OpenAI Agents SDK, and OpenCode.

The core product promise:

- Run the `dari` CLI against a repo checkout
- Deploy it once with a repo-root manifest
- Get a stable agent URL
- Create durable sessions backed by platform state
- Send multimodal messages into those sessions
- Run each message execution in an isolated E2B sandbox
- Manage secrets, logs, filesystem access, and retries

This document defines the initial implementation shape so engineering can start building without reopening core product decisions.

The published user-facing contract lives in `docs/` and `README.md`. This plan should add implementation detail behind that contract, not expand or contradict it.

## Product Decisions

- Product name: `Dari`
- CLI name: `dari`
- External product description: `README.md`
- Published product and API spec: `docs/`
- Internal implementation doc: `PLAN.md`
- Deployment model: hosted control plane
- Source flow: CLI-uploaded source snapshot
- Runtime support in v1: Python and TypeScript
- SDKs in v1:
  - Claude Agent SDK
  - OpenAI Agents SDK
  - OpenCode
- Execution substrate: E2B
- Durable execution model: platform-managed session execution
- Public API model:
  - `agents`
  - `versions`
  - `sessions`
  - `messages`
  - `files`
- Authentication: platform API keys
- Message submission:
  - `async` returning `202 Accepted` plus a message resource
  - `sync` for inline terminal results
- Message observation:
  - polling the message resource
  - SSE event streaming for live logs, output deltas, and terminal status
- CI bridge in v1: GitHub Actions calling `dari deploy`
- Native Git provider integration: deferred
- Retry ownership: platform-managed, configured in manifest

## Public Interfaces

### Manifest

The repo-root manifest is `dari.yml`.

Initial required fields:

- `name`
- `sdk`
- `entrypoint`

Initial supported sections:

- `runtime`
- `retries`
- `secrets`
- `env`

Post-v1 extension point, intentionally outside the current docs contract:

- `browser`

Initial semantics:

- `sdk` selects the adapter layer
- `entrypoint` identifies the Python object or TypeScript export to invoke
- `secrets` references platform-managed secret names, not inline values
- A future `browser.enabled: true` setting can request browser provisioning through Hyperbrowser
- Browser connection details would be injected into the E2B sandbox as an environment variable

### Resources

`Agent`

- Represents a hosted agent definition built from an uploaded source snapshot
- Has one stable agent URL and many versions
- Agent URL always points to the active version

`Version`

- Represents one immutable published version of an agent
- Is created from one uploaded source snapshot plus manifest-derived runtime metadata
- Becomes the active version for new sessions when published

`Session`

- Represents one durable conversation or task instance created from an agent
- Is pinned to the agent version active at session creation time
- Stores canonical session state, message history, and a user-facing filesystem workspace
- Is backed by durable platform state with platform-managed active execution

`Message`

- Represents one multimodal user input appended to a session
- Accepts typed parts such as text, file references, and image references
- Produces output, logs, and attempt metadata

`File`

- Represents either an uploaded asset for later message use or a file visible in the session workspace
- Supports the session-first file model exposed by the public API
- Is not tied to a single SDK provider

`Execution`

- Represents the internal processing unit for a message attempt
- Is backed by platform-managed message execution

### Initial API Surface

The first implementation should center on:

- `POST /v1/agents`
- `GET /v1/agents/{agent_id}`
- `POST /v1/agents/{agent_id}/versions`
- `POST /v1/agents/{agent_id}/sessions`
- `GET /v1/sessions/{session_id}`
- `POST /v1/sessions/{session_id}/messages`
- `POST /v1/sessions/{session_id}/messages/sync`
- `GET /v1/sessions/{session_id}/messages/{message_id}`
- `GET /v1/sessions/{session_id}/messages/{message_id}/events`
- `POST /v1/files`
- `GET /v1/sessions/{session_id}/files`

Browser-specific APIs can be added after the core deploy-and-message path exists.

## System Architecture

### Control Plane

Responsibilities:

- API authentication and authorization
- Agent CRUD
- Source upload metadata
- Version tracking
- Session creation and retrieval
- Message creation, retrieval, and event streaming
- File upload metadata
- Session filesystem metadata and path-based access
- Secret management
- Log metadata

### Dari CLI

Responsibilities:

- Read `dari.yml` from the repo root
- Validate and package a source snapshot from a local checkout or CI workspace
- Upload source and agent publish parameters to the control plane
- Support manual create-agent and publish-version flows
- Provide a stable interface that can be invoked directly by developers or from CI

### Build and Revision Pipeline

Responsibilities:

- Accept an uploaded source snapshot
- Parse and validate `dari.yml`
- Produce an immutable agent version
- Prepare runtime metadata for execution workers

The first implementation can keep the build step lightweight if the selected SDK path only requires source packaging plus runtime metadata.

### CI Integration

Responsibilities:

- Run `dari deploy` inside GitHub Actions or another CI system
- Inject platform API keys through CI-managed secrets
- Keep CI-triggered deploys on the same backend path as local CLI deploys
- Avoid introducing a separate source ingestion path for Git-hosted repos in v1

### Active Session Execution

The platform database is the source of truth for durable session state. The platform starts active session execution when a session is in use.

Execution responsibilities:

- Create and persist session state
- Accept message requests
- Queue new messages against the active session and process them in order
- Persist message execution lifecycle
- Coordinate retries
- Dispatch sandbox execution
- Capture terminal message status

Session durability and active execution lifetime are intentionally different:

- `session_id` is the durable public handle
- Session state must be persisted in the platform database, not only in worker memory
- At most one active execution handles a session while it is in use
- New messages for an active session are queued and processed in order
- Active execution can stop after idle timeout or explicit completion
- A later message for a session with no active execution can start active execution again for the same `session_id`

Suggested initial message statuses:

- `queued`
- `running`
- `completed`
- `failed`

### E2B Execution Layer

Responsibilities:

- Launch isolated sandbox per message attempt
- Inject agent-version env and secret material
- Invoke the selected SDK adapter
- Materialize uploaded files into the session filesystem
- Serve filesystem reads and writes by path
- Stream logs back to the platform

Sandbox policy assumptions:

- The sandbox filesystem is the working copy for a session while execution is active
- The platform exposes a session-level filesystem view regardless of the exact sandbox lifecycle
- The user-facing file model is files-by-path in the session workspace, not artifact promotion

### Bucket-Backed Workspaces

Bucket-backed workspaces are a supported production storage mode.

Product contract:

- The agent sees one session filesystem.
- Customer-owned storage is mounted into a scoped subtree at `/workspace/customer`.
- The platform derives one session prefix beneath a customer-approved base prefix:
  - GCS: `gs://bucket/base_prefix/sessions/{session_id}/`
  - S3: `s3://bucket/base_prefix/sessions/{session_id}/`
- The repo checkout, package installs, caches, and runtime internals stay on normal local disk.
- Start with one storage binding per session.

Provider choices:

- GCS:
  - `gcsfuse`
- AWS:
  - `Mountpoint for Amazon S3` (`mount-s3`)
  - do not standardize on community `s3fs-fuse`

Onboarding model:

- v1 uses manual customer cloud setup plus stored connection metadata in Dari.
- The customer shares:
  - provider
  - bucket
  - base prefix
  - target environment
- Customers should not upload long-lived cloud keys as the default integration path.

Production access model:

- GCS:
  - Dari publishes one Google service account per environment.
  - The customer grants that principal access to a dedicated bucket or a smaller scoped storage boundary when available.
  - `roles/storage.objectUser` is the default read/write role for a session workspace.
  - If CMEK is used, the customer must also grant access to the relevant KMS key.
- S3:
  - Dari publishes one AWS caller principal per environment and an external ID.
  - The customer creates a cross-account IAM role trusted by that principal.
  - The permissions policy is scoped to the bucket and base prefix only.
  - If SSE-KMS is used, the customer must also grant access to the relevant KMS key.

Operational caveats:

- Mounted storage is not a full POSIX filesystem.
- Bucket-backed workspaces are best suited to customer inputs, outputs, artifacts, and large generated files.
- They should not be used for repo checkouts, package installs, dependency caches, or other tooling that depends on local disk semantics.

### SDK Adapters

Three adapter implementations are needed first:

- Claude Agent SDK adapter
- OpenAI Agents SDK adapter
- OpenCode adapter

Responsibilities:

- Normalize invocation into a framework-neutral session and message contract
- Translate typed message parts into SDK-specific execution calls
- Normalize final output into the platform message record

The platform should not expose separate public APIs per provider.

### Browser Provisioning

This is post-MVP but should be designed now to avoid interface churn.

When a future `browser.enabled` setting is added:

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
- Version creation
- Stable agent URL
- Session creation
- Multimodal message creation
- File upload support for message attachments
- Session filesystem browsing by path
- Polling-based session retrieval and message status retrieval
- SSE event streaming for async message observation
- Database-backed durable session execution
- E2B sandbox execution per message attempt
- OpenAI Agents SDK adapter
- Claude Agent SDK adapter
- OpenCode adapter
- Secret injection
- Log capture
- Manifest-configured retries

Out of scope for this phase:

- Native GitHub App integration
- Hyperbrowser provisioning
- Webhooks
- UI-heavy operations
- Additional runtimes beyond Python and TypeScript

### Phase 2: Browser Provisioning

Deliver:

- Manifest-driven Hyperbrowser provisioning
- Browser connection env injection into E2B
- Failure handling for browser setup errors

### Phase 3: Platform Expansion

Potential follow-ons:

- Native Git provider integrations
- Commit- and PR-aware publish metadata
- Webhook notifications
- Richer operational dashboard
- Additional languages
- More SDK/runtime support
- Stronger publish controls and rollout options

## Data and Behavior Contracts

### Agent Behavior

- An agent is identified independently from its published versions
- Publishing a new version creates a new immutable version
- The stable agent URL remains constant across versions
- Manual publish is default behavior
- CI-triggered publish is opt-in

### Source Behavior

- The CLI uploads a source snapshot for each deploy or version publish
- An agent version is built from that uploaded snapshot, not from a mutable branch reference
- The backend may record optional source metadata such as commit SHA when the CLI runs in CI
- Native Git provider integrations should compile down to the same immutable version input model

### Session Behavior

- A session is tied to one agent version at creation time
- A session continues to target that pinned version even if the agent publishes a newer version later
- The platform stores canonical session state and message history
- The session record should expose the pinned `version_id` plus `last_message_id` and `last_message_status` when present
- If a session already has active execution, new messages are queued against that session and processed in order
- A session remains addressable by the same `session_id` even if active execution stops and later restarts for it

### Message Behavior

- A message is appended to one session
- Sending a message supports two submission paths:
  - async send returns `202 Accepted` plus a created message handle
  - sync send returns the terminal message record inline
- Async submission should return `Location` for the created message resource and `Retry-After` guidance for polling
- `GET /v1/sessions/{session_id}/messages/{message_id}` is the canonical status and result resource for a message.
- `GET /v1/sessions/{session_id}/messages/{message_id}/events` should stream logs, output deltas, and terminal status for an existing message.
- Event streaming is an observation path for an existing message, not a third submission mode.
- A message may have multiple attempts according to retry policy
- Message input supports typed parts, including text, file references, and image references
- Message records should expose `id`, `session_id`, `status`, `attempt`, `created_at`, `completed_at`, and `output` when available
- Final outputs should be stored as structured message output when possible
- Message status is the primary signal for whether a turn is done

### Retry Behavior

- Retry policy comes from the manifest
- The platform owns retry execution
- Message records should expose current attempt and terminal failure information

### Active Execution Behavior

- Active sessions may have an attached execution worker
- Sessions with no live work should not require an always-running execution worker
- Retention policy may eventually make an old session unavailable for reuse

### Secrets Behavior

- Secret values never live in repo config
- Manifest references only the secret names
- Secrets are resolved by the platform and injected at runtime

### File Behavior

- Files are uploaded before message submission and referenced by `file_id`
- File references are provider-neutral
- Images are represented as file-backed message parts, not a separate upload API
- Sessions expose a filesystem view that clients can browse by path
- The runtime may create or update files in the session workspace over time
- Clients should treat the session filesystem as the source of truth rather than depending on per-message file diffs
- The user-facing file model is the session filesystem rather than a separate artifact hierarchy

## Initial Acceptance Criteria

### README Acceptance

- A developer can understand what Dari is in under five minutes
- The README clearly separates current scope from planned scope
- The README includes one manifest example and one session/message API example

### Platform Acceptance

1. A Python OpenAI Agents repo can be deployed with `dari` from a local checkout and used to create a durable session through a stable agent URL.
2. A Python Claude Agent SDK repo can be deployed with `dari` from a local checkout and invoked through the same public session/message model.
3. A TypeScript OpenCode repo can be deployed with `dari` from a local checkout and invoked through the same public session/message model.
4. A second message sent to the same session continues the same durable conversation state.
5. A message can include uploaded file and image references.
6. A failing message retries according to manifest policy and exposes attempt count.
7. An async message can be observed through either message polling or message event streaming and reaches a terminal message record.
8. Logs and session files are available after sandbox completion.
9. Publishing a new source snapshot does not change the stable agent URL.
10. A session created before a newer publish remains pinned to its original version.
11. Running `dari deploy` from GitHub Actions on push creates a new version through the same publish path as local CLI usage.
12. An idle session remains resumable by `session_id` even if prior active execution for that session has already stopped.

## Open Items Intentionally Deferred

- Exact database schema
- Exact durable file storage backend
- Exact log storage backend
- Exact environment variable name used for Hyperbrowser CDP URL
- UI design for agent, session, and message operations
- Native Git provider integration contract

These are implementation details that can be decided during build-out without changing the product surface defined here.
