# Dari Routing Web

Standalone routing dashboard for `routing.dari.dev`.

## Local Development

```bash
npm install
VITE_ROUTING_API_PROXY_TARGET=http://localhost:8080 npm run dev
```

If `VITE_ROUTING_API_URL` is unset, browser requests use the current origin and
Vite proxies `/api/v1` and `/v1` to `VITE_ROUTING_API_PROXY_TARGET`.
