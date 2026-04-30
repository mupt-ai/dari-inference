# PI Kernel Worker

`services/pi-worker` runs the TypeScript Temporal worker that hosts the
deterministic Pi loop child workflow:

- `pi_loop_workflow`

The child workflow orchestrates stepped Pi boundaries, but schedules native Pi
kernel activities on the Python session worker task queue. The Python worker runs
`pi_loop_initialize` and `pi_loop_step` inside the session sandbox so project
`.pi/extensions` and extension-registered tools execute in the sandbox, not in
the trusted workflow worker process.

The Python session worker is responsible for:

- parent session workflow orchestration
- database persistence
- `pi_loop_initialize` and `pi_loop_step` sandbox-native Pi execution
- `run_provider_call` activity execution, including compaction-shaped LLM calls
- `run_tool_call` sandbox-backed host-tool execution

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

For local sandbox-native Pi execution, set `PI_SDK_IMPORT` on the Python session
worker to a sandbox-readable `@mupt-ai/pi-coding-agent` entrypoint or package
root. The sandbox runner uses this when native Pi is not installed in the
sandbox image's normal Node module resolution path.

## Production

Terraform provisions a dedicated Cloud Run worker pool named
`agent-host-pi-kernel-worker`. Deploys publish a separate image from
`services/pi-worker/Dockerfile` (not `Dockerfile.dev`), which still installs
`@mupt-ai/pi-coding-agent` from GitHub Packages.
