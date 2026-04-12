# PI Session Execution in Agent Host

This is an internal engineering note for how Agent Host currently runs PI-backed sessions, what state exists at each layer, and what is canonical after the durable-session-state change.

## End-to-end control flow

1. The API receives a user message and persists the canonical platform records in Postgres:
   - `sessions`
   - `messages`
   - `session_events`
2. The API starts or wakes the per-session Temporal workflow.
3. The Temporal session workflow owns ordered draining for that `session_id` and ensures there is at most one active execution path for the session at a time.
4. Worker activities load the pinned version, credentials, execution backend, and PI runtime state.
5. The worker drives the managed PI runner boundary by boundary inside a sandboxed Node runtime.
6. After each PI boundary, the worker persists:
   - normalized durable session/message events into Postgres
   - the canonical serialized PI session file into object storage
   - the object-storage pointer for that session into `session_runtime_states`
7. On a later turn, the worker restores the PI session file from object storage back into the sandbox before continuing.

## State ownership by layer

### Postgres

Postgres is the canonical platform record for:

- sessions and message records
- ordered session event log and message-level event stream
- the runtime metadata row in `session_runtime_states`

`session_runtime_states` is provider-neutral at the table level. For PI it currently stores:

- `session_id`
- `runtime_kind = "pi"`
- `session_file_bucket`
- `session_file_object_key`
- `updated_at`

Postgres does not store the full PI `.jsonl` transcript blob. It stores the durable platform model plus the pointer to the canonical PI session artifact.

### Object storage

Object storage is the canonical cross-turn home for the PI session file itself. That file is the serialized PI session `.jsonl` transcript.

Current implementation detail:

- v1 reuses the worker's configured source-snapshot object store and bucket
- PI session files are written under `session-runtimes/pi/<session_id>/session.jsonl`

This keeps the large append-only transcript out of Postgres while still making it durable outside the sandbox.

### Temporal

Temporal owns:

- session workflow lifetime
- ordered draining of queued messages
- at-most-one active execution per session
- the in-flight PI turn state while a workflow is live

The important distinction is:

- Temporal owns live execution state
- Temporal does not own the long-lived cross-turn conversation transcript

For PI, the live in-flight state is the `PiSessionExecutionState` carried between activities. The key field there is `loop_state_json`, which is PI's serialized `SessionLoopState`. That includes the nested PI core `LoopState` while a turn is mid-flight.

### Sandbox

The sandbox owns only the execution environment:

- workspace filesystem
- installed runtime bundle
- temporary caches under `.dari/`
- the reconstructed local PI session file used by the current process

The sandbox is no longer the source of truth for conversation continuity. If it disappears, the worker can recreate it from durable state.

### PI itself

PI has two different categories of state:

1. Durable session transcript:
   - one append-only `.jsonl` session file managed by `SessionManager`
   - this is the cross-turn conversational history and session metadata
2. In-flight loop state:
   - `SessionLoopState`
   - nested core `LoopState`
   - pending tool calls, prepared prompt state, retry/compaction state, terminal status for the current turn

The `.jsonl` file is the thing PI re-loads when a new turn starts. The loop state is the thing PI carries while the current turn is still running.

## What was true before this change

Before this change, Agent Host used PI's session-step API, but the wrapper constructed PI with:

- `SessionManager.inMemory(cwd)`

That meant PI's own durable file persistence was bypassed inside the managed runtime.

As a result:

- usable cross-turn continuity effectively depended on sandbox reuse
- if the same sandbox stayed warm, PI could keep context in process and on local wrapper caches
- if the sandbox went away, canonical PI conversation continuity was not durably reconstructable from platform-owned state

The wrapper also dropped a large amount of PI metadata on each step. PI produced:

- `sessionOps`
- `sessionEvents`
- `coreEvents`
- `providerRequestPayload`

but the wrapper collapsed that down to the final assistant output and the next action.

Also important:

- `.dari/pi-step-results`
- `.dari/pi-tool-results`

are only wrapper retry caches. They are not PI's canonical session state, and they must not be required for correctness.

## What is true after this change

### Canonical continuity path

The canonical resume path is now:

1. load the PI runtime metadata row from Postgres
2. download the canonical `.jsonl` PI session file from object storage
3. restore that file into the sandbox at a deterministic local path
4. open PI with a file-backed `SessionManager`
5. run one PI boundary
6. serialize the updated PI session file and write it back to object storage
7. persist normalized PI events into Postgres

### PI wrapper/runtime changes

The managed PI runtime now:

- uses a deterministic session file path under `.dari/pi-session.jsonl`
- restores that file from the durable session-file text when provided
- opens PI with `SessionManager.open(...)` instead of `SessionManager.inMemory(...)`
- returns `sessionFileText` after `initialize`, `step`, and `execute_tool_call`

The runner response also preserves the full PI step metadata coming back from upstream PI:

- `sessionOps`
- `sessionEvents`
- `coreEvents`
- `providerRequestPayload`

`providerRequestPayload` remains internal/debug-only and is not exposed on the public API.

### Durable PI event preservation

The worker no longer reduces PI activity to only the final assistant message. It now normalizes and persists intermediate PI events into Agent Host's durable event model, including:

- assistant turn start/end
- assistant text deltas
- prepared tool calls
- tool execution start/update/end
- session queue/compaction/auto-retry lifecycle events
- session persistence ops such as appended custom/session messages and compaction entries

The public `/v1` wire shapes do not change in this pass. The durable session/message event streams simply become more faithful to what PI actually did.

## Current ownership summary

- Postgres: canonical platform session/message records, durable event log, runtime-state pointer row
- Object storage: canonical PI `.jsonl` session transcript
- Temporal: live in-flight PI turn state and session execution ownership
- Sandbox: disposable execution environment and local reconstruction target
- PI: session-file semantics plus in-flight loop semantics

## Practical implications

- Cross-turn PI continuity no longer depends on sandbox reuse.
- Idle session timeout is safe because the next message can reconstruct PI state from durable storage.
- Sandbox loss is recoverable as long as Postgres and object storage are intact.
- `.dari/pi-step-results` and `.dari/pi-tool-results` are optional retry accelerators only.
