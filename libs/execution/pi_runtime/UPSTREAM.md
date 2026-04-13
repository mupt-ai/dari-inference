# Pi Runtime Source

- Upstream package: `@mupt-ai/pi-coding-agent`
- Pinned version: see [package.json](package.json)
- This directory should contain only the thin Agent Host runtime wrapper, not upstream Pi sources.

# Local Layout

- `agent_host_runtime.ts` wires the published Pi package into the managed Agent Host runtime.
- `runner.mjs` is a thin JSON stdin/stdout wrapper used by the Python worker.
- Worker images create a temporary `.npmrc` from a BuildKit secret for published-package installs.
- Local Docker Compose switches to a local `pi-mono` checkout when `PI_MONO_PATH` is set.

# Delta Policy

- Keep Agent Host-specific orchestration in this directory or in Python.
- Land reusable Pi changes in the upstream package, then bump the pinned version here.
- Do not vendor or copy upstream Pi package sources into this repo.
