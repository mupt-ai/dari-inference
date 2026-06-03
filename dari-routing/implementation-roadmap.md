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

- `@mupt-ai/pi-ai@0.75.0-mupt.2` is prepared on the `sync-upstream-pi-ai-mupt.2` branch.
- Publishing is blocked on npm org/package access for the new `@mupt-ai/pi-ai` package.
- Continue local routing development against the local synced package until npm org access is available.
- Once npm access is resolved, publish `@mupt-ai/pi-ai@0.75.0-mupt.2` with `--tag latest`, then switch routing dependencies from local/workspace resolution to the published package.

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
- Implemented `GET /health`, `GET /healthz`, `GET /v1/models`, and scaffolded `POST /v1/chat/completions`.
- `POST /v1/chat/completions` currently validates OpenAI-compatible request shape, applies explicit unsupported-field policy, normalizes into a router-core request, and selects direct versus routing-model mode.
- Pi-AI execution, auth, DB recording, and response adapters are still pending.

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
POST /v1/chat/completions
GET /v1/models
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
- provider-call recording

Add tool-call streaming after the text path is stable:

- `toolcall_start`
- `toolcall_delta`
- `toolcall_end`
- final non-streaming `message.tool_calls`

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
- docs for:
  - `Authorization: Bearer <dari_router_api_key>`
  - `X-Dari-Provider-Api-Key: <upstream_provider_key>`
  - Pi-style model slugs
  - supported/rejected fields
  - streaming behavior

A separate Mintlify docs service for the routing product can follow later.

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
- update `GET /v1/models` supported parameters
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
