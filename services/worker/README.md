# Worker Build Modes

`services/worker` runs the Python Temporal worker for Agent Host. It owns the
session workflow orchestration and the host-side activities that touch platform
state or external execution boundaries.

The deterministic Pi workflow kernel now runs in the separate
`services/pi-worker` TypeScript worker. The Python worker keeps orchestration,
message persistence, provider calls, compaction calls, and sandbox tool
execution on its side of the boundary.

This README covers the current build modes for the Python worker image.

The default worker build path installs the published `@mupt-ai/pi-coding-agent`
package from GitHub Packages. It now uses a BuildKit secret instead of a
`NODE_AUTH_TOKEN` build arg in both local Docker Compose and CI.

## Registry-backed local build

Leave `PI_MONO_PATH` unset in `.env`, export a GitHub token with package read
access, then build through Compose:

```bash
export GITHUB_TOKEN=ghp_...
docker compose build worker
docker compose up --build
```

No worker build path in this repo accepts `NODE_AUTH_TOKEN`.

## Local pi-mono source mode

Set `PI_MONO_PATH` in `.env` or in the shell before invoking Compose:

```bash
PI_MONO_PATH=/path/to/pi-mono
docker compose build worker
docker compose up --build
```

When `PI_MONO_PATH` is set, `compose.yml` passes that checkout as an additional
build context into `services/worker/Dockerfile.dev`, which builds the local
workspace packages and installs the local `@mupt-ai/pi-coding-agent` graph into
`/opt/pi_runtime`. In that mode `GITHUB_TOKEN` is not required.
