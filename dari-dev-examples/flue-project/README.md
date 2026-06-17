# Flue Project

Minimal Dari deployment for a normal Flue project.

```bash
npm install
dari auth login
dari credentials add OPENROUTER_API_KEY
dari deploy .
dari session send --agent chat "hello from Dari"
```

`dari.yml` names the hosted agent and declares the runtime secret used by the OpenRouter example:

```yaml
name: chat
sandbox:
  secrets:
    - OPENROUTER_API_KEY
```

The Flue agent lives at `agents/chat.ts` and default-exports `createAgent(...)`.
