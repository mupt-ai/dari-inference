# Dari Routing Backend Instructions

This is a minimal Bun TypeScript runtime for `model: "dari/routing"`.

Rules:

- Keep this service stateless: no DB, Supabase auth, billing, API-key CRUD, logs API, or provider-key storage here.
- Control-plane behavior belongs in `dari-backend`.
- Use Bun's native HTTP server unless the service grows beyond a few endpoints.
- Call `@mupt-ai/pi-ai` directly in-process. Do not reintroduce a Python backend or Node subprocess shim.
- Keep top-level request handlers short. Extract substantial lifecycle phases into cohesive modules with explicit contracts; do not replace large handlers with pass-through wrappers.
