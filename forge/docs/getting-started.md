# Getting started

Forge is an open-source framework for building deployable Pi-powered agents.

## Install

```bash
npm install @mupt-ai/forge
npm install -D @mupt-ai/forge-cli typescript
```

Forge uses the steppable Pi runtime package at runtime:

```bash
npm install @mupt-ai/pi-coding-agent
```

## Create an agent

```bash
forge init my-agent
cd my-agent
forge run --message "hello"
```

## Agent code

```ts
import { defineAgent } from "@mupt-ai/forge";

export default defineAgent(async ({ init, payload }) => {
  const agent = await init({ model: "anthropic/claude-sonnet-4-6" });
  const session = await agent.session(payload.sessionId);
  return session.prompt(payload.message);
});
```
