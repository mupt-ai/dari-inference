# Upstream Source

- Repository: `/Users/avyayvaradarajan/code/Mupt/core-dari-work/pi-mono`
- Commit: `7c364c4077fff2f83f7c0f7d37586830f4f378bf`
- Vendored package paths:
  - `packages/agent`
  - `packages/coding-agent`

# Local Layout

- `packages/agent/dist` is vendored as built runtime code.
- `packages/coding-agent/src` is vendored as source and executed with `tsx`.
- `runner.mjs` is a thin JSON stdin/stdout wrapper used by the Python worker.

# Delta Policy

- Keep the vendored Pi sources near-verbatim.
- Put agent-host-specific orchestration logic in Python, not in the vendored Pi code.
- Restrict Node-side logic to runtime reconstruction, step execution, and tool-call marshaling.
