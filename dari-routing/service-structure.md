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

Generation tracking records one inbound `routing_generations` row and one or
more `routing_provider_calls` rows. For streaming requests, the generation is
marked completed only after Pi emits a final `done` event with the final
assistant message. If the stream ends before that final event, the service
records a failed generation with `stream_interrupted` rather than reporting a
successful provider call.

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

The MVP should support a request mode where the caller selects a Dari-owned virtual routing model slug. The first slug should be `dari/routing`. Future slugs can map to different Dari-controlled selector models, for example `dari/routing2`.

MVP request extension:

```json
{
  "model": "dari/routing",
  "messages": [],
  "routing": {
    "candidate_models": [
      "openai/gpt-5-mini",
      "anthropic/claude-sonnet-4.5",
      "openrouter/deepseek/deepseek-v4-pro"
    ],
    "instructions": "Prefer cheaper models unless the task appears to need deep reasoning."
  }
}
```

The public extension should stay under `routing` rather than adding custom top-level request fields. The routing selector itself is service-owned and chosen by the virtual `dari/*` routing model slug; callers do not supply an arbitrary `router_model` per request.

The routing path is selected only by the top-level `model` value. If `model` is a concrete non-router model and the request includes `routing`, reject the request as invalid instead of silently ignoring the routing object.

For the first `dari/routing` implementation, `routing.candidate_models` is required. Later, stronger virtual router definitions may package their own allowed candidate set so callers can omit candidates for a specific Dari routing product.

The router should keep a small internal registry for virtual routing models:

```txt
dari/routing  -> openai/gpt-5.4-nano
```

This is conceptually similar to the generated model catalog, but routing models are Dari product choices rather than upstream provider inventory.

The `instructions` field is optional free text. It is appended to the routing selector prompt inside a bounded XML-style block and is used only to rank the caller-provided candidates.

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

For MVP candidate filtering, request capability requirements are strict route constraints. For example, if the request requires structured output or a specific tool-choice behavior, remove candidates whose Pi API adapter cannot satisfy that behavior before asking the routing model. If every candidate is removed, return a clear error without making the routing-model inference call.

## Routing Model Output Contract

The routing model must produce structured output ranking the effective candidate list.

Example internal schema:

```json
{
  "ranked_models": [
    "anthropic/claude-sonnet-4.5",
    "openai/gpt-5-mini"
  ]
}
```

Validation rules:

- each `ranked_models` entry must be exactly one of the effective candidates
- the first ranked model is the model the MVP executes
- the MVP does not implement fallback/escalation, but the ranked list preserves a clean future path
- output must parse as valid structured JSON
- invalid output is a router error or deterministic fallback, not an arbitrary model choice
- do not expose private route reasoning by default
- duplicate ranked entries should be deduplicated in first-seen order
- if valid effective candidates are omitted from `ranked_models`, append the missing candidates at the end in their original effective-candidate order

The selector should ideally return every effective candidate, but the append step keeps the ranking total and predictable if a provider omits entries despite the schema/prompt. If any returned entry is not one of the effective candidates, reject the selector output.

The selector call should itself use `pi-ai` with structured-output options, not a provider-specific SDK. This keeps OpenAI, Anthropic, OpenRouter, and future hosted routing-model behavior behind the same adapter boundary as normal execution.

The selector should request schema-constrained JSON output. The OpenAI-compatible public shape for the selector response format is:

```json
{
  "type": "json_schema",
  "json_schema": {
    "name": "dari_routing_selection",
    "strict": true,
    "schema": {
      "type": "object",
      "additionalProperties": false,
      "properties": {
        "ranked_models": {
          "type": "array",
          "items": {
            "type": "string",
            "enum": ["openai/gpt-5-mini", "anthropic/claude-sonnet-4.5"]
          },
          "minItems": 1
        }
      },
      "required": ["ranked_models"]
    }
  }
}
```

The internal pi-ai option uses the same schema with camel-case keys:

```json
{
  "type": "json_schema",
  "jsonSchema": {
    "name": "dari_routing_selection",
    "strict": true,
    "schema": {
      "type": "object",
      "additionalProperties": false,
      "properties": {
        "ranked_models": {
          "type": "array",
          "items": {
            "type": "string",
            "enum": ["openai/gpt-5-mini", "anthropic/claude-sonnet-4.5"]
          },
          "minItems": 1
        }
      },
      "required": ["ranked_models"]
    }
  }
}
```

Build the enum from the effective compatible candidate list for each request. The parser must still validate the returned list because provider structured-output support is provider-specific and because fallback selector models may be introduced later.

The routing model call is its own provider call:

```txt
providerCallId #1 -> routing model selection
providerCallId #2 -> selected model execution
```

Both calls should be recorded under the same `requestId`.

Generation metadata should record the virtual routing request and final route decision without storing prompt/completion content by default:

- requested virtual router slug, for example `dari/routing`
- concrete selector model used internally
- requested candidate model slugs
- effective compatible candidate model slugs
- normalized ranked model slugs
- selected execution model slug

Provider-call records should distinguish `purpose: "routing_selection"` from `purpose: "model_execution"` so later analysis can separate selector cost/latency/failure from final model execution.

## Routing Model Prompt Inputs

The MVP routing model prompt should stay simple and receive only:

- the effective compatible candidate list
- the deterministic recent conversation window
- optional `routing.instructions`

Do not send the full conversation by default. Long agent sessions can be large, expensive, and biased by stale context. The selector should see enough recent context to classify the current turn, not enough context to answer the task.

Build `<recent_conversation>` with this exact rule:

- if there is no previous conversation history, include only the current user message
- if there is previous conversation history, include the previous user message, the assistant response to that previous user message, and the current user message

Do not include a request-feature summary in the first implementation. Request features such as tools, images, structured output, reasoning, and estimated context length should still be enforced by deterministic candidate filtering before the selector runs. They can become selector prompt inputs later if real traffic shows that model ranking benefits from seeing them.

```txt
You are a model routing selector.

Rank the available models from most appropriate to least appropriate for the user's request.
You must only use model IDs from the available models list.
Return valid JSON only.

The response must match this shape:
{
  "ranked_models": ["model-id-1", "model-id-2"]
}

Rules:
- Include each available model at most once.
- The first model is the model the router will execute.
- Do not invent model IDs.
- Do not include explanations.

<routing_instructions>
...
</routing_instructions>

<recent_conversation>
...
</recent_conversation>

<available_models>
...
</available_models>
```

## BYOK And Routing Model Cost

If the routing model is Dari-owned, Dari pays for the routing-model selector call unless a later billing policy charges for routing overhead.

The selected execution model still uses BYOK for MVP:

```txt
Authorization: Bearer <dari_router_api_key>
X-Dari-Provider-Api-Key: <upstream_provider_key>
```

`X-Dari-Provider-Api-Key` is intentionally generic for the first version. It is passed to pi-ai as the selected provider's `apiKey`, and it is not stored.

If the selected model and routing model require different provider credentials, define that explicitly before enabling those combinations. MVP can restrict routing-model execution to service-owned router credentials and selected-model execution to BYOK.

Cross-provider BYOK routing should stay deferred until the credential contract is explicit. If a single `dari/routing` request can choose across multiple upstream providers, the service will need stored provider credentials, credential references, or optional provider-specific headers so the selected provider can be called with the right key.

Future routing-model catalog entries may use different upstream providers or self-hosted endpoints. At that point, each virtual routing model entry needs an explicit credential association, for example a secret name or credential reference. The MVP can use one service-owned selector provider key because only `dari/routing` is enabled.

## Initial MVP Behavior

Support two execution modes:

```txt
direct:
  model is a concrete Pi-style model slug
  router validates and executes it

routing_model:
  model is a Dari virtual routing model slug
  router computes effective candidates
  routing model ranks compatible candidates
  router executes first-ranked model
```

Do not implement fallback lists as a substitute for routing-model selection. Fallback after provider failure remains later work and should be before-first-token-only for streaming.
