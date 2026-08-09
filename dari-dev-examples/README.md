# Dari Managed Router Examples

Runnable examples for Dari's managed router path. Each example is a `router.yml` manifest that the Dari CLI can create as a hosted router.

These are intentionally separate from the self-hosted [Router Core examples](https://github.com/mupt-ai/agent-host/tree/main/dari-router-core/examples).

## Prerequisites

Install the [Dari CLI](https://github.com/mupt-ai/dari-cli) and authenticate with an organization that has access to the required provider keys:

```bash
curl -fsSL https://raw.githubusercontent.com/mupt-ai/dari-cli/main/install.sh | bash
dari auth login
dari router models
```

## Examples

- [`slm-router/`](slm-router) — automatic selection with Dari-managed provider keys.
- [`byok-router/`](byok-router) — automatic selection with a provider key read from your environment.
- [`custom-rules-router/`](custom-rules-router) — natural-language routing rules with explicit model and reasoning-level constraints.
- [`eval-router/`](eval-router) — automatic selection informed by an organization eval scorecard.

## Create A Router

From an example directory, create the managed router with its manifest:

```bash
cd slm-router
dari router create ./router.yml
```

The command prints the created router, including its `rtr_...` ID. Use `dari router get <router-id>` to inspect it later.

## Send A Request

Create a routing API key, then call the router endpoint returned by `dari router get`:

```bash
dari api-keys create --name local-router --type routing
export DARI_ROUTING_API_KEY=dari_...

curl https://routing.dari.dev/rtr_.../chat/completions \
  -H "Authorization: Bearer $DARI_ROUTING_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "dari/routing",
    "messages": [{"role": "user", "content": "Explain prompt caching."}]
  }'
```

The response includes the selected model and reasoning effort in `dari_routing`.

## Update Or Delete

```bash
dari router update <router-id> --model openai/gpt-5.6-sol
dari router delete <router-id>
```

Provider keys, model IDs, and reasoning levels must match the current catalog. Run `dari router models` before editing a manifest.
