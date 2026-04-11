# Pi Runtime Source

- Upstream package: `@mupt-ai/pi-coding-agent`
- Pinned version: see [package.json](/Users/avyayvaradarajan/.avyay-worktrees/avyay-pi-v1/libs/execution/pi_runtime/package.json)
- This directory should contain only the thin Agent Host runtime wrapper, not upstream Pi sources.

# Local Layout

- `agent_host_runtime.ts` wires the published Pi package into the managed Agent Host runtime.
- `runner.mjs` is a thin JSON stdin/stdout wrapper used by the Python worker.
- `.npmrc` points the `@mupt-ai` scope at GitHub Packages for installs in local dev, CI, and worker images.

# Delta Policy

- Keep Agent Host-specific orchestration in this directory or in Python.
- Land reusable Pi changes in the upstream package, then bump the pinned version here.
- Do not vendor or copy upstream Pi package sources into this repo.
