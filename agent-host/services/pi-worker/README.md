# PI Kernel Worker

`services/pi-worker` runs the TypeScript Temporal worker that hosts the
deterministic Pi workflow kernel APIs:

- `initializeWorkflowState(...)`
- `stepWorkflowState(...)`
- `captureWorkflowEnvironmentSnapshot(...)`
- `captureSessionLogSnapshot(...)`

This PI kernel worker does not execute provider calls or sandbox tools directly. It owns
only the deterministic stepping logic and persists serialized workflow
snapshots to external storage. The Python session worker remains responsible for:

- session workflow orchestration
- database persistence
- provider call activities
- compaction activities
- sandbox-backed tool execution

## Local Compose

The local `compose.yml` stack starts this service as `pi-kernel-worker` on the
`PI_KERNEL_TEMPORAL_TASK_QUEUE` queue. Without `PI_WORKFLOW_SNAPSHOT_BUCKET`,
snapshots stay in memory and disappear if that process restarts. Production
sets `PI_WORKFLOW_SNAPSHOT_BUCKET`, which switches snapshot storage to GCS.

For local Pi source mode, set `PI_MONO_PATH` to a `pi-mono` checkout before
building Compose. The dev Dockerfile packs the local `packages/ai`,
`packages/tui`, `packages/agent`, and `packages/coding-agent` workspaces into
the image instead of installing from GitHub Packages.

Without `PI_MONO_PATH`, the dev image falls back to the published
`@mupt-ai/pi-coding-agent` package, so local Compose builds require
`GITHUB_TOKEN` for GitHub Packages access.

## Production

Terraform provisions a dedicated Cloud Run worker pool named
`agent-host-pi-kernel-worker`. Deploys publish a separate image from
`services/pi-worker/Dockerfile`.
