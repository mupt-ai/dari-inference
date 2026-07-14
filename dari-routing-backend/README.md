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
```
