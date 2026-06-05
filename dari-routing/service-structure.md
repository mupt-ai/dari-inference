# Routing Service Structure

This document sketches the intended routing-service code layout and the first-class routing-model path.

## Goals

The service should support:

- OpenAI/OpenRouter-compatible public ingress first
- a future Pi-native ingress without rewriting the router core
- direct model execution
- model-selection execution, where a routing model chooses one concrete model from an allowed candidate list

The core rule is:

```txt
ingress adapters translate into one internal routing request
router core decides selected model
execution layer calls pi-ai
response adapter formats output for caller
```

## Rough Backend Layout

Expected top-level location:

```txt
dari-routing/
  Dockerfile
  Dockerfile.dev
  pyproject.toml
  uv.lock
  app/
    __main__.py
    main.py
    settings.py
    dependencies.py
    logging.py
    auth.py
    routes/
      health.py
      v1/
        chat_completions.py
        models.py
        auth.py
        api_keys.py
        usage.py
    middleware/
      request_id.py
      access_log.py
    schemas/
      openai_chat.py
      openai_errors.py
      routing.py
      pi_native.py
    adapters/
      ingress_openai_chat.py
      ingress_pi.py
      egress_openai_chat.py
      egress_pi.py
      sse.py
    core/
      field_policy.py
      model_registry.py
      route_request.py
      route_selector.py
      routing_model.py
      provider_selection.py
      usage.py
      errors.py
    execution/
      pi_ai_client.py
      provider_call.py
    storage/
      repositories.py
      models.py
  tests/
    test_chat_completions.py
    test_models.py
    test_field_policy.py
    test_routing_model.py
    test_openai_sse.py
  web/
    package.json
    src/
      routes/
        Login.tsx
        Home.tsx
        Generations.tsx
        Models.tsx
      lib/
        api.ts
        auth.ts
        models.ts
        generations.ts
```

Shared DB/domain/application code can still live under `dari-backend/libs/*` where the concept belongs. The key boundary is conceptual: route handlers, wire schemas, dashboard/docs, and billing surface stay in `dari-routing`, while shared DB/auth primitives can be imported explicitly from `dari-backend`.

Routing uses the shared agent-host `users` table for Supabase identity registration, but it does not call agent-host `/v1/me/bootstrap` and does not create organizations, memberships, credits, or tutorial state. Routing-owned state starts at `routing_api_keys`, `routing_generations`, and `routing_provider_calls`.

The initial dashboard is colocated under `dari-routing/web` so it can be split
into a separate `routing.dari.dev` deployment later without moving agent-host
frontend routes. It reuses the agent-host visual system and Supabase login
shape, but talks only to routing-owned endpoints:

```txt
GET    /api/v1/auth/config
GET    /api/v1/api-keys
POST   /api/v1/api-keys
DELETE /api/v1/api-keys/{api_key_id}
GET    /api/v1/generations
GET    /api/v1/models
```

## Future Pi-Native Ingress

Do not make OpenAI chat completions the internal service truth.

Use a normalized internal request shape that both OpenAI-compatible and Pi-native ingress can produce:

```txt
NormalizedRoutingRequest
  request_id
  caller/account/key context
  requested_model
  candidate_models
  context
  options
  routing_options
  response_mode
  metadata
```

Then:

```txt
OpenAI chat request -> ingress_openai_chat -> NormalizedRoutingRequest
Pi-native request   -> ingress_pi          -> NormalizedRoutingRequest
```

The future Pi-native endpoint should enter after auth and field policy, but before provider selection. That keeps it clean and avoids duplicating routing/execution/usage logic.

## Routing Model Support

The MVP should support a request mode where the caller asks a Dari-owned routing model to choose the execution model.

Conceptual request extension:

```json
{
  "model": "dari/router",
  "messages": [],
  "routing": {
    "router_model": "openai/gpt-5-mini",
    "candidate_models": [
      "openai/gpt-5-mini",
      "anthropic/claude-sonnet-4.5",
      "openrouter/deepseek/deepseek-v4-pro"
    ],
    "evals": [
      {
        "name": "task_family_accuracy",
        "description": "Historical pass rates for this task family.",
        "results": {
          "openai/gpt-5-mini": { "pass_rate": 0.88, "cost_index": 1 },
          "anthropic/claude-sonnet-4.5": { "pass_rate": 0.96, "cost_index": 5 }
        }
      }
    ]
  }
}
```

Field names are illustrative. The final public field should be namespaced enough to avoid conflicting with OpenAI/OpenRouter fields. Candidates:

```txt
routing
dari_routing
dari
```

Prefer one namespaced object rather than many top-level custom fields.

## Effective Candidate List

The routing model should not choose from arbitrary models.

Build an effective candidate list before calling the routing model:

```txt
effective_candidates =
  requested candidate_models, if provided
  intersect org/account allowed models
  intersect service-supported models
  intersect request capability requirements
  intersect provider-key availability
```

Capability requirements include:

- tools required
- images required
- structured output required
- streaming required
- max context length
- data policy constraints

If the effective list is empty, reject before calling the routing model.

If the request specifies a concrete non-router model, skip the routing model and execute directly.

## Routing Model Output Contract

The routing model must produce structured output selecting exactly one model from the effective candidate list.

Example internal schema:

```json
{
  "selected_model": "anthropic/claude-sonnet-4.5",
  "confidence": 0.82,
  "reason": "Higher historical pass rate for long tool-heavy coding tasks."
}
```

Validation rules:

- `selected_model` must be exactly one of the effective candidates
- output must parse as valid structured JSON
- invalid output is a router error or deterministic fallback, not an arbitrary model choice
- do not expose private route reasoning by default

The routing model call is its own provider call:

```txt
providerCallId #1 -> routing model selection
providerCallId #2 -> selected model execution
```

Both calls should be recorded under the same `requestId`.

## Routing Model Prompt Inputs

The routing model should receive only the information needed to select a model.

Candidate inputs:

- effective candidate list
- supported parameters/capabilities for each candidate
- task metadata from the request
- summarized request features
- user-provided evals/routing evidence
- optional policy constraints

Avoid sending full private prompts to the routing model unless required. For many routing decisions, summarized features are enough:

```txt
message_count
estimated_context_tokens
has_tools
has_images
requires_json_schema
task_type, if provided
latency/cost preference, if provided
```

This reduces cost, latency, and privacy risk.

## BYOK And Routing Model Cost

If the routing model is Dari-owned, Dari pays for the routing-model selector call unless a later billing policy charges for routing overhead.

The selected execution model still uses BYOK for MVP:

```txt
Authorization: Bearer <dari_router_api_key>
X-Dari-Provider-Api-Key: <upstream_provider_key>
```

`X-Dari-Provider-Api-Key` is intentionally generic for the first version. It is passed to pi-ai as the selected provider's `apiKey`, and it is not stored.

If the selected model and routing model require different provider credentials, define that explicitly before enabling those combinations. MVP can restrict routing-model execution to service-owned router credentials and selected-model execution to BYOK.

Cross-provider BYOK routing should stay deferred until the credential contract is explicit. If a single `dari/router` request can choose across multiple upstream providers, the service will need stored provider credentials, credential references, or optional provider-specific headers so the selected provider can be called with the right key.

## Initial MVP Behavior

Support two execution modes:

```txt
direct:
  model is a concrete Pi-style model slug
  router validates and executes it

routing_model:
  model is a Dari router slug, or routing options request model selection
  router computes effective candidates
  routing model selects exactly one candidate
  router executes selected model
```

Do not implement fallback lists as a substitute for routing-model selection. Fallback after provider failure remains later work and should be before-first-token-only for streaming.
