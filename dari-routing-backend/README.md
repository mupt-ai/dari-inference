# Dari Routing Backend

The hosted routing service: the open-source [gateway](../dari/packages/gateway) runtime composed with Dari's hosted platform.

`src/platform/hosted_platform.ts` implements the gateway's `GatewayPlatform` over the control plane in `dari-backend` (org auth, routing API key resolution, managed/BYOK provider keys, personal subscriptions, prefix state, usage billing, and request ingest), plus Sentry and PostHog. `src/http/server.ts` adds the hosted-only routes (`/v1/request-costs`, `/v1/auto-router/select`) and the selector chain in `src/strategies/selector_backends.ts`. Everything that translates protocols, executes providers, or decides routes lives in the gateway; change it there. Install the `dari/` workspace, which holds the gateway and router, before this package:

```bash
(cd ../dari && bun install --frozen-lockfile && cd packages/router && bun run build)
bun install --frozen-lockfile
```

After editing gateway files, new files need `rm -rf node_modules/@mupt-ai/dari-gateway && bun install` before hosted code can import them.

`POST /v1/request-costs` accepts `{ "request_ids": ["<request UUID>"] }` with the same
Bearer API key used for inference. The service reads them straight from the request
log, scoped to that exact key and organization; no prompts, credentials, or provider resolution are returned. Unknown
IDs are omitted and incomplete or estimated pricing is null. The response marks
`complete: false` when any requested ID is not yet available, so callers must not sum
partial results. `model_cost_usd` is a
provider reference-rate equivalent, not subscription cash billed; sandbox, selector
infrastructure, and router fees are excluded. `dari router request-costs <UUID>...` exposes the same read-only lookup.

## Local development

```bash
bun run dev
```

Routes:

- `GET /healthz`
- `POST /{router_id}/chat/completions`

Runtime env:

```env
DARI_BACKEND_INTERNAL_URL=http://localhost:8080
DARI_ROUTING_INTERNAL_TOKEN=...
# Activity reads (the gateway's src/activity), over a read-only connection
# as the routing_activity login.
DARI_ACTIVITY_DATABASE_URL=postgres://routing_activity:...@host:5432/agent_host
# The request log, billing, and request-cost lookups, written and read as
# the routing_service login (routing_service_writer grants).
DARI_ROUTING_DATABASE_URL=postgres://routing_service:...@host:5432/agent_host
DARI_ROUTING_DATABASE_POOL_SIZE=3
# Request content blobs, where the control plane reads them.
OBJECT_STORE_BACKEND=gcs
ROUTING_LOG_BUCKET=...
DARI_ROUTING_SELECTOR_API_KEY=...
# Who answers router resolve: python (the control plane, default), shadow
# (the control plane's answer served, src/resolve's composed and compared),
# or direct (src/resolve's, from Postgres). shadow and direct need the
# routing database, the credential KMS key, and the Dari-managed keys.
DARI_ROUTING_RESOLVE_MODE=python
DARI_MANAGED_OPENAI_API_KEY=...
DARI_MANAGED_ANTHROPIC_API_KEY=...
DARI_MANAGED_FIREWORKS_API_KEY=...
DARI_MANAGED_META_AI_API_KEY=...
DARI_MANAGED_XAI_API_KEY=...
DARI_CONVERSATION_TITLE_MODEL=openai/gpt-5.6-luna
DARI_ROUTING_GRPO_POLICY_ENDPOINT=https://your-policy-service.example.com/v1
DARI_ROUTING_GRPO_POLICY_TOKEN=...
DARI_ROUTING_GRPO_POLICY_MODEL=router-grpo-fullctx150-nf4

# TypeSafe Jev. Decides per request which eval cards (the organization's plus
# the public catalog) the selector sees, and selects when Dari's policy is
# unavailable. Endpoint, model, and timeout are package constants.
DARI_ROUTING_JEV_API_KEY=...

# Optional observability. Blank/unset values keep each integration disabled.
SENTRY_DSN=
SENTRY_RELEASE=
POSTHOG_API_KEY=
POSTHOG_HOST=https://us.i.posthog.com
DARI_ENV=local
```

Every router, including the standard `/v1` default router, selects through one
chain: Dari's trained policy; when its endpoint fails, Jev; and when Jev also
fails, `openai/gpt-6-luna` (on `DARI_ROUTING_SELECTOR_API_KEY`). Custom routers
restrict the candidates to their rule and default targets, and their rules are
appended to the selector's system prompt. The chain is constructed at server
startup and passed explicitly through the request path.
The policy endpoint may be deployed on Modal, but Modal is deployment
infrastructure rather than a routing mode.

Sentry reports server-side failures through a scrubbed request context that
never includes headers, query strings, bodies, prompts, messages, provider
keys, or credentials. PostHog emits only router outcome metadata such as safe
IDs, model/reasoning slugs, counts, status, usage, cost, and latency. Both
clients flush during graceful server shutdown.

Conversation-title inference uses the routing service's existing OpenAI
credential and the required, independently configured
`DARI_CONVERSATION_TITLE_MODEL` while retaining its own prompt and direct
provider call.
