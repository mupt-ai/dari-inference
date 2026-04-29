# PI Kernel Worker

`services/pi-worker` runs the TypeScript Temporal worker that hosts the
deterministic Pi loop workflow and internal kernel activities:

- `pi_loop_workflow`
- `pi_loop_initialize`
- `pi_loop_step`

This Pi worker does not execute provider calls or sandbox tools directly. It owns
the Pi loop orchestration and persists serialized workflow snapshots to external
storage. The Python session worker remains responsible for:

- parent session workflow orchestration
- database persistence
- `run_provider_call` activity execution, including compaction-shaped LLM calls
- `run_tool_call` sandbox-backed tool execution

## Local Compose

The local `compose.yml` stack starts this service as `pi-kernel-worker` on the
`PI_KERNEL_TEMPORAL_TASK_QUEUE` queue. Compose sets
`PI_WORKFLOW_SNAPSHOT_STORE_BACKEND=filesystem`, so workflow snapshots survive
worker restarts in a local Docker volume. Production still infers `gcs` when
`PI_WORKFLOW_SNAPSHOT_BUCKET` is configured. The in-memory snapshot store now
exists only as an explicit test helper.

`PI_MONO_PATH` must be set to a local `pi-mono` checkout before building
Compose — the dev Dockerfile has no GitHub Packages fallback and will refuse
to build without it. It packs the local `packages/ai`, `packages/tui`,
`packages/agent`, and `packages/coding-agent` workspaces into the image.

## Production

Terraform provisions a dedicated Cloud Run worker pool named
`agent-host-pi-kernel-worker`. Deploys publish a separate image from
`services/pi-worker/Dockerfile` (not `Dockerfile.dev`), which still installs
`@mupt-ai/pi-coding-agent` from GitHub Packages.
