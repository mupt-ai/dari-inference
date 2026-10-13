# Dari Routing Backend

Minimal Bun runtime for `model: "dari/routing"` chat completions.

The control plane lives in `dari-backend`: org auth, routing API key creation, managed/BYOK provider keys, and internal key resolution. This service is stateless and handles runtime routing plus content-free request pricing lookups.

`POST /v1/request-costs` accepts `{ "request_ids": ["<request UUID>"] }` with the same
Bearer API key used for inference. The control plane scopes records to that exact key
and organization; no prompts, credentials, or provider resolution are returned. Unknown
IDs are omitted and incomplete or estimated pricing is null. The response marks
`complete: false` when any requested ID is not yet available, so callers must not sum
partial results. `model_cost_usd` is a
provider reference-rate equivalent, not subscription cash billed; sandbox, selector
infrastructure, and router fees are excluded. Deploy the additive control-plane endpoint
before this runtime. `dari router request-costs <UUID>...` exposes the same read-only lookup.

## Local development

```bash
bun install
bun run dev
```

Routes:

- `GET /healthz`
- `POST /{router_id}/chat/completions`

Runtime env:

```env
DARI_BACKEND_INTERNAL_URL=http://localhost:8080
DARI_ROUTING_INTERNAL_TOKEN=...
DARI_ROUTING_SELECTOR_MODEL=openai/gpt-5.6-luna
DARI_ROUTING_SELECTOR_API_KEY=...
DARI_CONVERSATION_TITLE_MODEL=openai/gpt-5.6-luna
DARI_ROUTING_GRPO_POLICY_ENDPOINT=https://your-policy-service.example.com/v1
DARI_ROUTING_GRPO_POLICY_TOKEN=...
DARI_ROUTING_GRPO_POLICY_MODEL=router-grpo-fullctx150-nf4

# Optional: let routers opt into TypeSafe Jev (routing_selector="jev" via the API).
# Endpoint, model, and timeout are package constants.
DARI_ROUTING_JEV_API_KEY=

# Optional observability. Blank/unset values keep each integration disabled.
SENTRY_DSN=
SENTRY_RELEASE=
POSTHOG_API_KEY=
POSTHOG_HOST=https://us.i.posthog.com
DARI_ENV=local
```

Custom routers use the configured LLM selector. Dari-strategy routers, including
the standard `/v1` default router, use Dari's trained policy by default; a
router opts into TypeSafe's Jev model via `createJevSelector` in
`@mupt-ai/dari-router` by setting `routing_selector="jev"` through the router
API (no UI yet). All backends are constructed at server startup and passed
explicitly through the request path; a Jev router without
`DARI_ROUTING_JEV_API_KEY` fails its request explicitly instead of silently
changing routing behavior. The policy endpoint may be deployed on Modal, but
Modal is deployment infrastructure rather than a routing mode.

Sentry reports server-side failures through a scrubbed request context that
never includes headers, query strings, bodies, prompts, messages, provider
keys, or credentials. PostHog emits only router outcome metadata such as safe
IDs, model/reasoning slugs, counts, status, usage, cost, and latency. Both
clients flush during graceful server shutdown.

Conversation-title inference uses the routing service's existing OpenAI
credential and the required, independently configured
`DARI_CONVERSATION_TITLE_MODEL` while retaining its own prompt and direct
provider call.
