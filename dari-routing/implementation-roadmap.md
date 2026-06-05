# Dari Routing Implementation Roadmap

This roadmap reflects the current implementation order for the public routing MVP.

The main sequencing decision is:

```txt
sync @mupt-ai/pi-ai base early
deploy routing MVP with current pi-ai support
add the four pi-ai compatibility features after the service is live
```

## 1. Commit Routing Notes

Commit the planning docs in this folder before implementation starts:

- `README.md`
- `payload-option-decisions.md`
- `openrouter-api-options.md`
- `implementation-roadmap.md`
- `service-structure.md`
- `AGENTS.md`

## 2. Sync `@mupt-ai/pi-ai` Base

Use the clean `steppable-pi-mupt2` worktree.

Target:

- base on `v0.75.0-mupt.1`
- sync `packages/ai` to upstream Pi 0.78
- keep only compatibility fixes required for the repo check to pass
- do not add `stop`, `topP`, `frequencyPenalty`, or `responseFormat` yet

Expected verification:

```txt
npm run check
```

Commit this as the upstream/base sync only.

## 3. Point Routing Service At Synced Pi-AI

Make the routing service use the synced `@mupt-ai/pi-ai` base or the package strategy chosen for the MVP.

The MVP should start from the same Pi-AI base that will later receive the four feature additions.

Current package status:

- Routing uses the published `@mupt-ai/pi-ai@0.78.0-mupt.1` package.
- Agent-host API and worker images intentionally continue to use the older package version configured in `dari-backend/pi-runtime-packages.env`.
- Routing Docker images install Node 22.19+ because `@mupt-ai/pi-ai@0.78.0-mupt.1` requires `node >=22.19.0`.
- The four feature additions are still separate follow-up work after the routing service is online.

## 4. Create Routing Service Skeleton

Add the standalone routing service shape:

- service/package layout
- HTTP server
- health endpoints
- settings/env config
- request IDs
- structured logging
- local dev command

Initial status:

- `dari-routing` now exists as a top-level FastAPI service package.
- Implemented `GET /health`, `GET /healthz`, `GET /api/v1/models`, and scaffolded `POST /api/v1/chat/completions`.
- `POST /api/v1/chat/completions` validates OpenAI-compatible request shape, applies explicit unsupported-field policy, normalizes into a router-core request, selects direct versus routing-model mode, executes direct model calls through pi-ai, and adapts results back into OpenAI-compatible non-streaming or SSE streaming responses.
- Auth, DB recording, usage persistence, and routing-model execution are still pending.

## 5. Add Routing DB And Auth Foundation

Use the existing agent-host Postgres setup, but separate routing-owned tables.

Initial table candidates:

```txt
routing_api_keys
routing_requests
routing_provider_calls
routing_usage_rollups
```

Auth decisions:

- use the existing Supabase identity
- do not call agent-host `POST /v1/me/bootstrap` for routing-only users
- verify user login through agent-host `GET /v1/auth/userinfo` or equivalent lightweight JWT verification
- use separate router API keys for inference calls
- authenticate inference with `Authorization: Bearer <dari_router_api_key>`
- accept upstream BYOK provider key with `X-Dari-Provider-Api-Key`

Do not store plaintext router API keys. Store hashes plus prefixes and show the full key only once.

## 6. Implement First API MVP

Implement:

```txt
POST /api/v1/chat/completions
GET /api/v1/models
```

API behavior:

- OpenAI/OpenRouter-compatible request/response shape
- Pi-style public model slugs
- direct model execution and a clean path for Dari routing-model execution
- current Pi-AI-supported fields only
- in-code request field policy config
- clear rejection for unsupported fields
- no public Pi-native endpoint yet unless agent-host integration requires it

Fields not supported by current Pi-AI should be rejected or omitted until the later feature commits land.

Current implementation status:

- direct execution is wired through the Node pi-ai runner
- BYOK provider key header is passed through as the pi-ai `apiKey` option
- model registry is generated from pi-ai chat metadata into `app/generated/models.json`; it currently exposes `openai`, `anthropic`, and `openrouter` models supported by the MVP BYOK key shape
- `/models` exposes model-specific `reasoning_levels`, and chat completion requests reject unsupported or missing-required `reasoning_effort` before provider execution
- accepted execution fields include `model`, `messages`, `stream`, `temperature`, `max_tokens`, `max_completion_tokens`, `reasoning_effort`, `metadata`, `user`, `stream_options.include_usage`, `tools`, `tool_choice`, `stop`, `top_p`, `frequency_penalty`, and `response_format`, with selected-model compatibility checks
- unsupported/deferred compatibility fields still fail loudly at the field-policy boundary
- `dari/routing` virtual routing-model selection uses `openai/gpt-5.4-nano` through pi-ai structured output, filters incompatible candidates, executes the selected concrete model, and records selector metadata/provider calls when generation tracking is enabled
- deployed routing selector credentials are exposed as `DARI_ROUTING_SELECTOR_PROVIDER_API_KEY` from the existing OpenAI runtime secret managed by Terraform/Secret Manager

## 7. Implement Response Adapters

Add OpenAI-compatible adapters over Pi-AI execution.

Non-streaming:

```txt
Pi final AssistantMessage -> chat.completion
```

Streaming:

```txt
Pi AssistantMessageEventStream -> SSE chat.completion.chunk events -> [DONE]
```

Cover:

- text deltas
- final finish reason
- basic usage when available
- normalized error shape
- provider-call recording, once DB persistence is added

Add tool-call streaming after the text path is stable:

- `toolcall_start`
- `toolcall_delta`
- `toolcall_end`
- final non-streaming `message.tool_calls`

Current implementation status:

- non-streaming Pi `AssistantMessage` responses map to `chat.completion`
- streaming Pi `AssistantMessageEventStream` responses map to OpenAI-compatible `chat.completion.chunk` SSE frames plus `[DONE]`
- `stream_options.include_usage` emits a final empty-choices usage chunk when final usage is available
- Pi tool-call stream events and final tool-call blocks are mapped to OpenAI-compatible `tool_calls`

## 8. Local And Live Verification

Verify with real keys:

- OpenAI direct
- Anthropic direct
- OpenRouter

Test:

- streaming
- non-streaming
- BYOK provider key path
- unsupported-field rejection
- request/provider-call recording
- usage recording where provider reports usage

OpenRouter execution requires an OpenRouter API key. OpenAI and Anthropic keys only test direct provider paths.

Current verification status:

- local routing tests pass
- live provider tests pass for OpenAI direct, Anthropic direct, and OpenRouter, covering non-streaming, SSE streaming, BYOK, and the currently supported request options
- current Anthropic smoke model is `anthropic/claude-haiku-4-5-20251001`, matching the available model list for the test key
- Docker image build passes with Node and the pinned pi-ai package installed

## 9. Deploy MVP

Deploy the MVP before adding the four Pi-AI feature commits.

Use GCP/Cloud Run through Terraform and existing agent-host GitHub Actions patterns.

Initial infra scope:

- one new routing service
- service account
- env/secrets
- DB migration path
- Cloud Run deploy
- coarse auth/rate-limit/abuse controls
- path toward `routing.dari.dev`

Do not manually change GCP resources outside Terraform.

Initial deploy wiring status:

- `dari-routing` is deployed as its own Cloud Run service from the top-level service folder.
- The service uses its own runtime service account.
- It connects to the existing agent-host Postgres database over the shared private network.
- Routing-owned state should still live in separate routing tables.
- Dev/prod Terraform variables default to `dev-routing.dari.dev` and `routing.dari.dev`.
- The shared global HTTPS load balancer gets host-based routing for the routing service.
- GitHub deploy builds and pushes a separate `dari-routing` image, deploys it with `gcloud run deploy`, and verifies `/healthz` through the Cloud Run service URL.
- DNS still has to be pointed at the shared load balancer IP before the routing hostnames can serve valid managed certificates.

Open deploy TODO:

- Add DNS `A` records for `dev-routing.dari.dev` and `routing.dari.dev` to the shared load balancer IP from Terraform output `routing_load_balancer_ip_address`.

## 10. Public Docs And Dashboard Minimum

Minimum launch surface:

- sign in with shared Supabase auth
- create/list/revoke router API keys
- show issued key once
- basic usage/recent request view
- searchable model catalog
- docs for:
  - `Authorization: Bearer <dari_router_api_key>`
  - `X-Dari-Provider-Api-Key: <upstream_provider_key>`
  - Pi-style model slugs
  - supported/rejected fields
  - streaming behavior

A separate Mintlify docs service for the routing product can follow later.

Current dashboard status:

- `dari-routing/web` contains the initial standalone routing frontend.
- Login uses the routing service's `GET /api/v1/auth/config` endpoint and the shared Supabase project.
- The app does not call agent-host bootstrap or create organizations.
- Implemented pages are API keys, executions, and models.
- Deployment wiring for serving the web app at `routing.dari.dev` is still separate follow-up work.

## 11. Add Four Pi-AI Feature Commits

After the service is deployed and verified, add one focused `pi-ai` commit per feature:

1. `stop`
2. `topP`
3. `frequencyPenalty`
4. `responseFormat`

Each feature should update:

- public types
- provider adapters where support is clear
- tests
- changelog
- provider/API support matrix in these docs

Run `npm run check` after code changes.

## 12. Expand Router Compatibility

For each new Pi-AI feature:

- update in-code request field policy
- update `GET /api/v1/models` supported parameters
- update docs
- add provider verification
- redeploy

Structured output should be treated as correctness-sensitive:

- map when selected provider/model supports it
- reroute if routing policy allows
- reject clearly otherwise

## 13. Post-MVP Additions

Defer these until the deployed service works:

- `parallel_tool_calls` for tested `openai-completions` and OpenRouter chat paths
- OpenRouter `provider` routing fields
- fallback model lists
- virtual `dari/*` slugs
- provider-key vault
- Anthropic-native `/messages`
- OpenAI Responses `/responses`
- advanced eval/routing policy loop

Do not defer the architectural seam for routing-model selection. The first service structure should keep model selection in the shared router core so a Dari routing model can be added without rewriting ingress or response adapters.

## MVP Checklist

Core inference:

- [x] OpenRouter-compatible canonical paths: `POST /api/v1/chat/completions`, `GET /api/v1/models`.
- [x] `/v1` aliases kept for OpenAI-style compatibility.
- [x] OpenAI/OpenRouter-style ingress for the supported chat-completions subset.
- [x] Normalize supported fields into internal router request and Pi context/options.
- [x] Execute direct Pi-style model slugs through pi-ai.
- [x] Return OpenAI-compatible non-streaming `chat.completion` responses.
- [x] Return OpenAI-compatible SSE `chat.completion.chunk` responses plus `[DONE]`.
- [x] BYOK provider key accepted through `X-Dari-Provider-Api-Key`.
- [x] Clear unsupported-field errors for deferred OpenRouter/OpenAI fields.
- [x] Reject model slugs outside the public routing catalog before provider execution.
- [x] Reject malformed or unsupported nested message content instead of silently dropping it.
- [x] Reject image input when the selected model is text-only.
- [x] Live verification against OpenAI, Anthropic, and OpenRouter for supported fields.

MVP still required:

- [x] Validate `Authorization: Bearer <dari_router_api_key>`.
- [x] Add routing-owned DB migrations/tables for API keys, generations, and provider calls. Routing reuses the shared agent-host `users` table for Supabase identity registration and does not run agent-host org bootstrap.
- [x] Implement router API key lifecycle: create, list, revoke, show issued key once.
- [x] Record request/provider-call visibility for direct calls: `requestId`, selected model/provider, upstream status/error, latency, and token usage where available.
- [x] Return `X-Generation-Id` for request/generation correlation.
- [x] Persist generation metadata and usage for direct non-streaming calls; streaming currently records status and selected model, with token rollup to improve later.
- [ ] Add basic usage rollups/views for dashboard/API consumption if the first dashboard needs them.
- [ ] Store upstream provider ids internally when available, such as OpenRouter `gen-...`, upstream request ids, and upstream response ids. Default public responses should expose Dari-owned ids; upstream ids can be shown later in admin/support/debug views or an explicit opt-in provider-metadata mode.
- [x] Add `GET /api/v1/generation?id=...` after persistence exists.
- [ ] Keep prompt/completion content storage off by default; add `GET /api/v1/generation/content?id=...` only behind explicit opt-in body logging.
- [x] Implement `dari/routing` virtual routing-model selection over effective candidate models and optional routing instructions.
- [x] Persist routing metadata for routed generations: virtual router slug, selector model, requested/effective candidates, normalized ranking, and selected execution model.
- [x] Persist two provider-call records for routed generations where possible: `routing_selection` for the selector call and `model_execution` for the selected model call.
- [x] Add dashboard/login surface for routing API keys, recent executions, and searchable model catalog.
- [ ] Finish production deployment verification behind `routing.dari.dev`.
- [ ] Add DNS records for `dev-routing.dari.dev` and `routing.dari.dev`.
- [x] Publish/use `@mupt-ai/pi-ai@0.78.0-mupt.1` for the routing image while keeping agent-host API/worker on the old shared package version.
- [ ] Publish public docs/examples for `/api/v1`, BYOK headers, Pi-style model slugs, supported fields, streaming, and errors.

Deferred from MVP:

- [ ] `GET /api/v1/credits`; defer until Dari-side billing/credits exists.
- [ ] OpenRouter provider routing fields; defer until provider metadata/routing policy is implemented.
- [ ] OpenRouter `models` fallback lists; defer until a customer need or fallback policy is concrete.
- [ ] `GET /api/v1/providers`, `GET /api/v1/models/count`, and `GET /api/v1/models/{author}/{slug}/endpoints`; defer until richer provider/model metadata exists.
- [x] `response_format`, `stop`, `top_p`, and `frequency_penalty`; wired through router to `@mupt-ai/pi-ai@0.78.0-mupt.1` with selected-model fail-loud policy.
- [x] `tools` and `tool_choice`; wired through router for OpenAI-compatible function tools with selected-model fail-loud policy.
- [ ] `parallel_tool_calls`; defer until provider stream behavior is hardened.
- [ ] Pi-native public endpoint, Anthropic `/messages`, and OpenAI `/responses`.

Routing E2E checklist:

- [ ] Concrete direct model request still works with auth and `X-Dari-Provider-Api-Key`.
- [ ] `model: "dari/routing"` requires `routing.candidate_models`.
- [ ] `routing` with a concrete model is rejected.
- [ ] Candidate filtering rejects or removes models that cannot satisfy requested strict fields.
- [ ] Selector call uses schema-constrained `ranked_models` output through pi-ai.
- [ ] Selector ranking is deduplicated and missing valid candidates are appended.
- [ ] Selected first-ranked model is executed through pi-ai.
- [ ] Non-streaming routed response is OpenAI-compatible.
- [ ] Streaming routed response emits OpenAI-compatible SSE chunks and `[DONE]`.
- [ ] Generation tracking records the inbound generation, selector provider call, and final execution provider call.
- [ ] Smoke OpenAI, Anthropic, and OpenRouter direct paths, plus at least one routed request.
