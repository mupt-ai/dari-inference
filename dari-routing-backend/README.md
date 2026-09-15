# Dari Routing Backend

Minimal Bun runtime for `model: "dari/routing"` chat completions.

The control plane lives in `dari-backend`: org auth, routing API key creation, managed/BYOK provider keys, and internal key resolution. This service is stateless and only handles runtime routing.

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
DARI_IMAGE_DESCRIPTION_MODEL=openai/gpt-5.6-luna
DARI_ROUTING_GRPO_POLICY_ENDPOINT=https://your-policy-service.example.com/v1
DARI_ROUTING_GRPO_POLICY_TOKEN=...
DARI_ROUTING_GRPO_POLICY_MODEL=router-grpo-fullctx150-nf4

# Optional observability. Blank/unset values keep each integration disabled.
SENTRY_DSN=
SENTRY_RELEASE=
POSTHOG_API_KEY=
POSTHOG_HOST=https://us.i.posthog.com
DARI_ENV=local
```

Custom routers use the configured LLM selector. SLM routers, including the
standard `/v1` default router, use the GRPO policy endpoint. Both backends are
constructed at server startup and passed explicitly through the request path;
missing configuration fails startup instead of silently changing routing
behavior. The GRPO endpoint may be deployed on Modal, but Modal is deployment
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

Routers with image descriptions enabled send each image once to the required
`DARI_IMAGE_DESCRIPTION_MODEL` with the same credential and hand the selector
the returned one-sentence description in place of its image placeholder.
