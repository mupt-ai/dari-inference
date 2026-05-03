# Forge

Forge is an open-source framework for building deployable Pi-powered agents.

Build Pi-powered agents locally, self-hosted, or on managed cloud infrastructure.

```ts
import { defineAgent } from "@mupt-ai/forge";

export default defineAgent(async ({ init, payload }) => {
  const agent = await init({
    model: "anthropic/claude-sonnet-4-6",
    extensions: ["./.pi/extensions/hello.ts"],
  });

  const session = await agent.session(payload.sessionId);
  return await session.prompt(payload.message);
});
```

```bash
forge init
forge run --message "hello"
forge build
forge deploy --target managed
```

## Examples

- `examples/hello-world` — minimal prompt-based Forge agent.
- `examples/pi-extension` — snapshots and loads a real Pi extension tool.
- `examples/support-agent` — practical support workflow with a local knowledge base, custom tool, detached `task()`, and Markdown `skill()`.
- `examples/approval-step` — explicit `session.step()` / `session.advance()` flow for human approval or custom model routing.

## Packages

- `packages/sdk` — TypeScript authoring API published as `@mupt-ai/forge`. It also owns Forge's internal build/runtime modules, exposed as package subpaths such as `@mupt-ai/forge/bundler`, `@mupt-ai/forge/runtime`, and `@mupt-ai/forge/runners`.
- `packages/cli` — `forge` command.

This directory is standalone and does not import from any other part of the monorepo.
