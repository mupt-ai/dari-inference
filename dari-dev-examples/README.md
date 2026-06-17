# dari-dev-examples

Runnable example bundles for Dari.

## Setup

```bash
dari auth login
dari credentials add OPENROUTER_API_KEY
```

## Examples

- [`flue-project/`](flue-project) — minimal TypeScript Flue agent using OpenRouter.

## Run

```bash
dari deploy flue-project
dari session send --agent chat "hello from Flue"
```

Dari deploys normal Flue projects. Keep `dari.yml` to `name` plus any declared runtime env/secrets, and put prompts, models, and agent behavior in Flue code.
