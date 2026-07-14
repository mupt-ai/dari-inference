# Dari Routing Backend Instructions

This is a minimal Bun TypeScript runtime for `model: "dari/routing"`.

Rules:

- Keep this service stateless: no DB, Supabase auth, billing, API-key CRUD, logs API, or provider-key storage here.
- Control-plane behavior belongs in `dari-backend`.
- Use Bun's native HTTP server unless the service grows beyond a few endpoints.
- Call `@mupt-ai/pi-ai` directly in-process. Do not reintroduce a Python backend or Node subprocess shim.
- When adding Codex/agent-harness protocol coverage, update `codexModelsResponse` in `src/ingress/codex_models.ts` and the matching tests so `/v1/models` advertises only capabilities this runtime actually supports. Do not claim hosted tools, stateful `previous_response_id`, WebSocket Responses, or Anthropic Messages support until the corresponding endpoints and round-trip behavior are implemented.
- Keep top-level request handlers short. Extract substantial lifecycle phases into cohesive modules with explicit contracts; do not replace large handlers with pass-through wrappers.
