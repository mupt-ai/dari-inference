# Dari

Dari gives applications and coding agents one OpenAI-compatible endpoint that selects a model and reasoning effort (`off`, `minimal`, `low`, `medium`, `high`, `xhigh`, or `max`) for each request.

Dari has two related product surfaces:
- **Managed Dari Router** selects a model and reasoning effort for each OpenAI-compatible request. Every organization gets a default router at `/v1`; you can edit its model set, record benchmark scorecards ("evals") that routing draws on automatically, bring provider keys, or define additional routers in YAML with custom rules.
- **Router Core framework** lets you self-host the routing boundary with `@mupt-ai/dari-router`, your own policy, and Pi AI or custom executors.

This monorepo contains the router platform along with the web app, CLI, public docs, and reusable routing core.

[Documentation](https://docs.dari.dev) · [Dashboard](https://app.dari.dev) · [Public CLI](https://github.com/mupt-ai/dari)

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

## Managed router examples

The managed path lets you define routers as YAML manifests and create them with the public CLI. The [`dari/packages/router/examples/managed/`](dari/packages/router/examples/managed/) directory contains examples for automatic selection, BYOK, custom rules, and eval-backed routing.

```bash
curl -fsSL https://raw.githubusercontent.com/mupt-ai/dari/main/install.sh | bash
dari auth login
dari router create dari/packages/router/examples/managed/dari/router.yml
dari router get <router-id>
```

Use a routing API key with the returned endpoint to send OpenAI-compatible requests. For self-hosted routing, see [`dari/packages/router/examples/`](dari/packages/router/examples/).

See the [Dari CLI README](dari/README.md) for router commands and YAML manifest fields.

## Repository guide

This is the platform monorepo. Projects are kept side by side with their own build and ownership boundaries:

| Path | Purpose | Distribution |
| --- | --- | --- |
| `dari/` | The public open-source repository: the Go CLI at its root (router, credential, organization, and coding-agent workflows, plus the local gateway), `packages/router` (the TypeScript model-selection and cache-aware cost pipeline, with managed-router YAML examples), `packages/gateway` (the self-hostable gateway runtime), and `inference/` (the optional Python/Metal local engine). Released together at one version | Mirrored to [`mupt-ai/dari`](https://github.com/mupt-ai/dari); the CLI and gateway binaries ship in its releases, and the packages publish to npm as [`@mupt-ai/dari-router`](https://www.npmjs.com/package/@mupt-ai/dari-router) and [`@mupt-ai/dari-gateway`](https://www.npmjs.com/package/@mupt-ai/dari-gateway) |
| `dari-pareto/` | Static and interactive React Pareto frontier plots for eval results | Apache-2.0 package published as [`@mupt-ai/dari-pareto`](https://www.npmjs.com/package/@mupt-ai/dari-pareto) and mirrored to [`mupt-ai/dari-pareto`](https://github.com/mupt-ai/dari-pareto) |
| `dari-docs/` | Mintlify source for [docs.dari.dev](https://docs.dari.dev) | Public documentation source in this monorepo |
| `dari-backend/` | Control plane API | Hosted platform code; not mirrored as a standalone public repository |
| `dari-routing-backend/` | OpenAI-compatible routing runtime | Hosted platform code; not mirrored as a standalone public repository |
| `dari-frontend/` | Authenticated dashboard | Hosted platform code; not mirrored as a standalone public repository |
| `dari-landing-page/` | Marketing site | Hosted site source in this monorepo |
| `dari-training/` | Routing data, evaluation, and training experiments | Internal experiment code; generated datasets and runs stay untracked |

The release mirror rewrites the public subtree histories. External pull requests should target the standalone public repositories only when their contribution policy says they are accepted; otherwise work in this monorepo.

## Local development

Local development requires Docker with Compose, Python 3.12+ with uv, Go, Bun, Node.js/npm, and a Supabase project configured for Google login and the local callback URL. The exact setup for each subproject lives in its `AGENTS.md` or README.

Copy the environment template and provide the Supabase values from your project's API settings:

```bash
cp .env.example .env
# Set SUPABASE_URL and SUPABASE_PUBLISHABLE_KEY in .env.

docker compose up -d --build \
  postgres db-migrate api routing web

docker compose ps
```

Compose chooses open localhost ports by default so multiple worktrees can run together. Discover them with:

```bash
docker compose port api 8080
docker compose port routing 8080
docker compose port web 5173
```

When `VITE_ROUTING_URL` is unset, the web app sends routing requests through its
same-origin `/_routing` Vite proxy, so the routing service can keep its random
host port. Set `VITE_ROUTING_URL` only when the browser needs a different
routing origin.

To fetch the current public benchmark evals into local Postgres, run the
opt-in one-shot Compose service:

```bash
docker compose --profile public-evals run --rm public-evals
```

This waits for the database migration service, syncs evals from their public
upstream sources, and exits. It requires network access; normal Compose startup
does not fetch benchmark data.

Run checks from the relevant project:

```bash
# Backend and shared Python libraries
(cd dari-backend && uv sync --group dev --frozen && uv run pytest tests)

# Public CLI
(cd dari && go vet ./... && go test -race ./... && go build ./...)

# Routing core
(cd dari && bun install --frozen-lockfile && cd packages/router && bun run typecheck && bun test && bun run build)

# Pareto plotting
(cd dari-pareto && bun install --frozen-lockfile && bun run typecheck && bun test && bun run test:package)

# Routing runtime
(cd dari-routing-backend && bun install --frozen-lockfile && bun run typecheck && bun test)

# Web app unit tier
(cd dari-frontend && bun install --frozen-lockfile && bun run typecheck && bun run test && bun run build)

# Web app browser smoke tier (isolated Compose + Playwright)
(cd dari-frontend && bun install --frozen-lockfile && bunx playwright install chromium && bun run test:browser)
```

Read [AGENTS.md](AGENTS.md) before changing the monorepo. Subprojects with their own `AGENTS.md` add more specific instructions.

Never commit API keys, provider credentials, source conversations, benchmark datasets, or generated model runs.

## Licensing

This monorepo does not currently declare one repository-wide license. `dari/` and `dari-pareto/` are licensed under Apache-2.0; do not assume that license applies to the other directories. The standalone public mirrors should be treated according to the license files present in those repositories.
