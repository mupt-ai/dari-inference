# Worker Build Modes

`services/worker` runs the current control-plane harness implementation for
Dari. Today, that means the Pi harness, which coordinates session and message
work and uses sandboxes when execution is needed.

This README covers the current worker build modes for that Pi-backed
implementation.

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
