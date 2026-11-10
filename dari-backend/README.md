# Dari Control Plane

The Dari control plane owns organization authentication, managed-router configuration, provider credentials, eval scorecards, routing API keys, and routing activity. The stateless routing runtime lives in [`dari-routing-backend`](../dari-routing-backend/).

## Managed routers

Create a router from a public YAML manifest with the Dari CLI:

```yaml
name: Production Router
enabled_models:
  - openai/gpt-5.6-sol
  - anthropic/claude-sonnet-5
provider_key_sources:
  openai: managed
  anthropic: managed
routing_strategy: dari
```

```bash
dari auth login
dari router create ./router.yml
dari router get <router-id>
```

The managed router supports automatic Dari selection, natural-language `custom_config` rules, BYOK provider keys through `provider_key_envs`, model reasoning-level constraints, Fast Mode, and imported eval scorecards. Public examples live in [`dari/packages/router/examples/managed`](../dari/packages/router/examples/managed/).

## Local development

Start the control plane dependencies from the monorepo root:

```bash
docker compose up -d --build postgres db-migrate api routing
```

The API requires the environment configured by the root Compose setup. The routing runtime resolves router configuration and provider credentials through the control plane's internal API.

## Deployed environment diagnostics

For approved read-only access to the deployed `dev` or `prod` database and
retained routing blobs, follow
[`libs/db/README.md#deployed-environment-human-diagnostics`](libs/db/README.md#deployed-environment-human-diagnostics).
Use only the documented read-only helpers.

## Router resources

The API exposes organization-scoped resources for:

- routers and router model configuration
- provider credentials and managed-key selection
- routing API keys
- eval scorecards and imported router evals
- routed-request activity and usage

For the public API contract and managed-router workflow, see [`dari-docs/router`](../dari-docs/router/) and the [Dari documentation](https://docs.dari.dev/router/create-a-router).
