# Dari Managed Router Examples

These are runnable public `router.yml` manifests for Dari's managed router. They show automatic selection, Bring Your Own Key (BYOK), custom routing rules, and eval-backed selection. Each example can be created as a hosted router with the Dari CLI.

## Prerequisites

Install the [Dari CLI](https://github.com/mupt-ai/dari-cli), sign in, and inspect the current model catalog:

```bash
curl -fsSL https://raw.githubusercontent.com/mupt-ai/dari-cli/main/install.sh | bash
dari auth login
dari router models
```

Your organization needs access to the providers and models used by an example. For BYOK examples, export the provider key named in that example's README.

## Examples

- [`slm-router/`](slm-router) — automatic selection with managed provider credentials.
- [`byok-router/`](byok-router) — automatic selection with a provider key from your environment.
- [`custom-rules-router/`](custom-rules-router) — natural-language rules with explicit model and reasoning-level constraints.
- [`eval-router/`](eval-router) — automatic selection informed by an organization eval scorecard.

## Create And Call A Router

From an example directory:

```bash
cd slm-router
dari router create ./router.yml
dari router get <router_id>
```

Create a Routing key and call the endpoint returned by `dari router get`:

```bash
dari api-keys create --name example-client --type routing
export DARI_ROUTING_API_KEY="dari_..."

curl https://routing.dari.dev/rtr_.../chat/completions \
  -H "Authorization: Bearer $DARI_ROUTING_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"dari/routing","messages":[{"role":"user","content":"Explain prompt caching."}]}'
```

Run `dari router models` before editing a manifest. Model IDs and reasoning levels must match the current catalog.
