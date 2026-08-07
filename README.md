# Dari

Dari gives applications and coding agents one OpenAI-compatible endpoint that selects a model and reasoning effort (`off`, `minimal`, `low`, `medium`, `high`, `xhigh`, or `max`) for each request.

Dari has two related product surfaces:
- **Dari Router** selects a model and reasoning effort for each OpenAI-compatible request. Every organization gets a default router at `/v1`; you can edit its model set, add benchmark scorecards ("evals"), bring provider keys, or create additional routers with custom rules.
- **Hosted agent APIs** deploy TypeScript Flue projects as versioned HTTP agents. A hosted agent can call models directly or use a Dari Router as its model backend; the two surfaces work together but can also be used independently.

This monorepo contains both product surfaces along with the web app, CLI, public docs, reusable routing core, and hosted-agent runtime.

[Documentation](https://docs.dari.dev) · [Dashboard](https://app.dari.dev) · [Public CLI](https://github.com/mupt-ai/dari-cli) · [Examples](https://github.com/mupt-ai/dari-dev-examples)

## Send a first routed request

You need a Dari account and a **Routing** API key. Create the key on the **API Keys** page in the [dashboard](https://app.dari.dev), then call the default router:

```bash
export DARI_ROUTING_API_KEY="dari_..."

curl https://routing.dari.dev/v1/chat/completions \
  -H "Authorization: Bearer $DARI_ROUTING_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "dari/routing",
    "messages": [
      {"role": "user", "content": "Explain why prompt caching matters."}
    ]
  }'
```

The response is an OpenAI-compatible chat completion. The `dari_routing` extension object includes `selected_model` and `reasoning_effort` for the request. You can edit the default router in the dashboard or create a separate router whose URL begins `https://routing.dari.dev/rtr_.../v1`, with different models, provider credentials, eval scorecards, and rules.

See the [router quickstart](https://docs.dari.dev/router/quickstart) for current default models and troubleshooting.

## Use Dari with coding agents

Dari can sit behind tools that support an OpenAI-compatible model provider. For example, Pi can use the default router through `~/.pi/agent/models.json`:

```json
{
  "providers": {
    "dari": {
      "baseUrl": "https://routing.dari.dev/v1",
      "api": "openai-completions",
      "apiKey": "$DARI_ROUTING_API_KEY",
      "compat": {
        "sendSessionAffinityHeaders": true
      },
      "models": [
        {
          "id": "dari/routing",
          "name": "Dari Router",
          "reasoning": false,
          "contextWindow": 1000000
        }
      ]
    }
  }
}
```

```bash
pi --provider dari --model dari/routing
```

The session-affinity headers keep turns from one coding session grouped together in Dari's activity view. Follow the [Pi](https://docs.dari.dev/router/coding-agents/pi), [Codex](https://docs.dari.dev/router/coding-agents/codex), or [Claude Code](https://docs.dari.dev/router/coding-agents/claude-code) guide for tool-specific setup and context-window guidance.

## Hosted agent APIs

Dari also publishes normal [Flue](https://www.npmjs.com/package/@flue/runtime) projects as versioned, hosted agents. A Flue project is a TypeScript package with `agents/<name>.ts` that default-exports a `createAgent(...)` definition; the checked-in [`flue-project`](dari-dev-examples/flue-project) is the minimal example. Flue owns the agent loop—models, prompts, tools, connectors, and memory—while Dari owns deployment, runtime credentials, sessions, message history, files, and logs.

Install the public CLI and start from the checked-in example:

```bash
curl -fsSL https://raw.githubusercontent.com/mupt-ai/dari-cli/main/install.sh | bash

git clone https://github.com/mupt-ai/dari-dev-examples.git
cd dari-dev-examples/flue-project
npm install

dari auth login
dari credentials add OPENROUTER_API_KEY
dari deploy .
dari session send --agent chat "hello from Dari"
```

`dari credentials add OPENROUTER_API_KEY` prompts for the value and stores it for the current organization. `dari deploy .` creates the agent on the first publish and adds a version on later publishes. The name `chat` in `--agent chat` comes from `name: chat` in the example's `dari.yml`. Existing sessions remain pinned to the version active when they were created. `dari session send --agent chat ...` creates a session, submits the first message, and prints the resulting CLI response without requiring a placeholder agent ID.

See the [Dari CLI README](dari-cli/README.md) for management keys, headless CI, router commands, deployments, sessions, credentials, and agent versions.

## Repository guide

This is the platform monorepo. Projects are kept side by side with their own build and ownership boundaries:

| Path | Purpose | Distribution |
| --- | --- | --- |
| `dari-cli/` | Go CLI for router, agent, session, credential, and organization workflows | Mirrored to [`mupt-ai/dari-cli`](https://github.com/mupt-ai/dari-cli) on release |
| `dari-dev-examples/` | Runnable Flue projects | Mirrored to [`mupt-ai/dari-dev-examples`](https://github.com/mupt-ai/dari-dev-examples) on release |
| `dari-skill/` | Coding-agent instructions for deploying Dari agents | Mirrored to `mupt-ai/dari-skill` on release |
| `dari-router-core/` | Pure TypeScript model-selection and cache-aware cost pipeline | Apache-2.0 package consumed from this monorepo; not yet registry-published |
| `dari-docs/` | Mintlify source for [docs.dari.dev](https://docs.dari.dev) | Public documentation source in this monorepo |
| `dari-backend/` | Control plane API and hosted-agent worker | Hosted platform code; not mirrored as a standalone public repository |
| `dari-routing-backend/` | OpenAI-compatible routing runtime | Hosted platform code; not mirrored as a standalone public repository |
| `dari-frontend/` | Authenticated dashboard | Hosted platform code; not mirrored as a standalone public repository |
| `dari-landing-page/` | Marketing site | Hosted site source in this monorepo |
| `llm-router-lab/` | Routing data, evaluation, and training experiments | Internal experiment code; generated datasets and runs stay untracked |

The release mirror rewrites the public subtree histories. External pull requests should target the standalone public repositories only when their contribution policy says they are accepted; otherwise work in this monorepo.

## Local development

Local development requires Docker with Compose, Python 3.12+ with uv, Go, Bun, Node.js/npm, and a Supabase project configured for Google login and the local callback URL. The exact setup for each subproject lives in its `AGENTS.md` or README.

Copy the environment template and provide the Supabase values from your project's API settings:

```bash
cp .env.example .env
# Set SUPABASE_URL and SUPABASE_PUBLISHABLE_KEY in .env.

docker compose up -d --build \
  postgres db-migrate api routing flue-worker web

docker compose ps
```

Compose chooses open localhost ports by default so multiple worktrees can run together. Discover them with:

```bash
docker compose port api 8080
docker compose port routing 8080
docker compose port web 5173
```

Run checks from the relevant project:

```bash
# Backend and shared Python libraries
(cd dari-backend && uv sync --group dev --frozen && uv run pytest tests)

# Public CLI
(cd dari-cli && go vet ./... && go test -race ./... && go build ./...)

# Routing core
(cd dari-router-core && bun install --frozen-lockfile && bun run typecheck && bun test && bun run build)

# Routing runtime
(cd dari-routing-backend && bun install --frozen-lockfile && bun run typecheck && bun test)

# Web app unit tier
(cd dari-frontend && bun install --frozen-lockfile && bun run typecheck && bun run test && bun run build)

# Web app browser smoke tier (isolated Compose + Playwright)
(cd dari-frontend && bun install --frozen-lockfile && bunx playwright install chromium && bun run test:browser)

# CLI/API/worker/routing system tier (no browser)
bash e2e/scripts/run.sh
```

Read [AGENTS.md](AGENTS.md) before changing the monorepo. Subprojects with their own `AGENTS.md` add more specific instructions.

Never commit API keys, provider credentials, source conversations, benchmark datasets, or generated model runs.

## Licensing

This monorepo does not currently declare one repository-wide license. `dari-router-core/` is licensed under Apache-2.0; do not assume that license applies to the other directories. The standalone public mirrors should be treated according to the license files present in those repositories.
