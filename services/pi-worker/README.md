# PI Kernel Worker

`services/pi-worker` runs the TypeScript Temporal worker that hosts the
deterministic Pi workflow kernel APIs:

- `initializeWorkflowState(...)`
- `stepWorkflowState(...)`
- `captureWorkflowEnvironmentSnapshot(...)`
- `captureSessionLogSnapshot(...)`

This worker does not execute provider calls or sandbox tools directly. It owns
only the deterministic stepping logic and persists serialized workflow
snapshots to external storage. The Python worker remains responsible for:

- session workflow orchestration
- database persistence
- provider call activities
- compaction activities
- sandbox-backed tool execution

## Local Compose

The local `compose.yml` stack starts this service as `pi-worker` on the
`PI_KERNEL_TEMPORAL_TASK_QUEUE` queue and stores workflow snapshots in the
named `pi-worker-snapshots` volume.

For local Pi source mode, set `PI_MONO_PATH` to a `pi-mono` checkout before
building Compose. The dev Dockerfile mirrors the Python worker path and packs
the local `packages/ai`, `packages/tui`, `packages/agent`, and
`packages/coding-agent` workspaces into the image instead of installing from
GitHub Packages.

## Production

Terraform provisions a dedicated Cloud Run worker pool named
`agent-host-pi-worker`. Deploys publish a separate image from
`services/pi-worker/Dockerfile`.
