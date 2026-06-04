# Dari Routing Instructions

This folder contains the standalone Dari routing service and its planning notes. Keep the service implementation and documents current as implementation decisions are made.

When changing router behavior, update the relevant code and notes in this folder in the same branch:

- `README.md` for high-level architecture, service boundaries, and endpoint shape.
- `payload-option-decisions.md` for request fields, supported/deferred payload options, provider support, unsupported-field policy, BYOK, routing maps, and public-readiness decisions.
- `pi-ai-mvp-feature-support.md` for detailed support findings on MVP fields that span OpenRouter, upstream provider APIs, and `packages/ai` adapter behavior.
- `openrouter-api-options.md` for OpenRouter/OpenAI-compatible request options and migration compatibility notes.
- `implementation-roadmap.md` for the current implementation sequence and deployment order.
- `service-structure.md` for code layout, future Pi-native ingress, and routing-model selection design.

Rules:

- Prefer Pi-style model identity in docs: explicit provider plus model id. Do not make exact OpenRouter slug compatibility the primary namespace unless the implementation intentionally adds it as an alias.
- Track provider/API support for added features as `yes`, `conditional`, `no`, or `unknown`; do not claim support before tests prove it.
- Unsupported fields that affect output guarantees should fail loudly in public APIs. Only harmless metadata may be accepted or ignored intentionally.
- Treat fallback model lists and advanced routing as later features unless an implementation task explicitly includes them.
- Keep MVP notes pragmatic: coarse auth/rate-limit/abuse controls are enough initially; avoid designing a full billing/control plane before the service exists.
- Until npm org access is available, routing development may use the local synced `@mupt-ai/pi-ai` package. Keep the follow-up to publish `@mupt-ai/pi-ai@0.75.0-mupt.2` documented in `implementation-roadmap.md`, and update routing dependencies once the package is published.
- The routing service is conceptually separate from agent-host. It may import shared DB/auth primitives from `dari-backend`, but HTTP routes, request/response schemas, dashboard/docs, billing surface, and deployment ownership should stay in `dari-routing`.
