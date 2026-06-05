# Dari Routing Service Notes

Standalone public-facing model router backed by `pi-ai`.

## Local Development

Run the service from this folder:

```bash
uv sync --group dev
uv run python -m app
```

Initial routes:

- `GET /health`
- `GET /healthz`
- `GET /api/v1/auth/config`
- `GET /api/v1/models`
- `GET /api/v1/api-keys`
- `POST /api/v1/api-keys`
- `DELETE /api/v1/api-keys/{api_key_id}`
- `GET /api/v1/generations`
- `GET /api/v1/generation?id=...`
- `POST /api/v1/chat/completions`

`POST /api/v1/chat/completions` validates the OpenAI-compatible request subset, executes supported direct model requests through pi-ai, and returns OpenAI-compatible buffered or SSE streaming responses.

Inference requests require:

```txt
Authorization: Bearer <dari_router_api_key>
X-Dari-Provider-Api-Key: <upstream_provider_key>
```

The router API key is a Dari-owned key for auth, tracking, and coarse limits. The provider key is BYOK and is used only for the upstream provider call.

The initial routing dashboard lives in `web/` and is intended to become the
`routing.dari.dev` frontend. It uses the shared Supabase project for login, but
does not call agent-host bootstrap or create agent-host organizations.

Local dashboard development:

```bash
cd web
npm install
VITE_ROUTING_API_PROXY_TARGET=http://localhost:8080 npm run dev
```

Dashboard pages:

- login
- routing API key create/list/revoke
- recent generation/provider-call metadata
- searchable model catalog

Current supported request fields:

- `model`
- `messages`
- `stream`
- `temperature`
- `max_tokens`
- `max_completion_tokens`
- `tools`
- `tool_choice`
- `stop`
- `top_p`
- `frequency_penalty`
- `response_format`
- `reasoning_effort`
- `stream_options.include_usage`
- `metadata`
- `user`
- `routing`

Unsupported behavior-changing fields are rejected by default instead of silently ignored. Provider-conditional fields are validated after model resolution so the error can name the selected model and Pi API adapter. `parallel_tool_calls` remains deferred.

Refresh the public model registry from the pi-ai chat catalog with:

```bash
DARI_PI_AI_IMPORT=/path/to/pi/packages/ai/src/index.ts node scripts/generate_model_registry.mjs
```

The checked-in `app/generated/models.json` file is loaded at service startup. It is generated from pi-ai metadata for currently exposed BYOK providers, not fetched from providers on every `/models` request and not stored in the DB. It is a compatibility catalog, not a live-certified availability list for every model/provider route. Representative OpenAI, Anthropic, and OpenRouter paths are smoke-tested; individual generated entries can still fail if an upstream provider route is stale, deprecated, or unavailable.

## Goal

Build a model execution and routing service that can serve both public API customers and Dari-managed agents.

These notes are not a final implementation spec. Treat the routing, cache, compatibility, and MVP sections as points of consideration to evaluate against actual customer needs, seed-stage scope, and the eventual agent-host integration path.

See also:

- [Payload option decisions](./payload-option-decisions.md)
- [Pi-AI MVP feature support](./pi-ai-mvp-feature-support.md)
- [OpenRouter API options reference](./openrouter-api-options.md)
- [Implementation roadmap](./implementation-roadmap.md)
- [Service structure](./service-structure.md)

The router should not be only an OpenRouter clone. The stronger platform shape is:

```txt
Public compatibility APIs
+ Pi-native API
+ shared router core
+ pi-ai provider execution
+ later agent-host integration
```

The service should let public customers migrate by swapping API endpoints, while still preserving a Pi-native request path for Dari agents and future multi-agent routing.

## Proposed Service Shape

```txt
Ingress adapters
  OpenAI/OpenRouter-compatible chat completions
  Pi-native complete/stream
  Anthropic-compatible messages later if needed

        ↓

Shared router core
  auth
  model registry
  request normalization
  routing policy
  provider selection
  billing and usage
  observability and eval traces
  fallback and retry

        ↓

pi-ai execution
  Pi Context -> provider payload
  provider stream -> Pi assistant event stream

        ↓

Response adapters
  Pi stream/message -> OpenAI-compatible response
  Pi stream/message -> Pi-native response
  Pi stream/message -> Anthropic-compatible response later if needed
```

## Why Pi-Native Internally

If this is a router, the service needs an intermediate common format. Pi is the best internal format because Pi already models the shape that agents actually use.

Pi `Context` contains:

```ts
{
  systemPrompt?: string;
  messages: Message[];
  tools?: Tool[];
}
```

That gives the router visibility into:

- system prompt
- user messages
- assistant messages
- tool result messages
- text blocks
- thinking blocks
- tool calls
- image blocks
- usage
- stop reasons
- provider/model metadata
- provider signatures and cache hints

This is better than making OpenAI chat completions the internal truth because OpenAI-compatible messages flatten or omit several pieces of agent state.

When we say "the router can make decisions using the same shape the agent actually uses," we mean the router can inspect a real Pi provider request and tell what kind of agent step it is:

- plain answer
- tool selection
- tool-result recovery
- long reasoning step
- code-edit planning step
- image-input step
- retry/fallback step

That matters for routing. A cheap model may be fine for summarization or simple tool selection, but not for a high-risk reasoning step after repeated tool failures.

## Public API Surfaces

For public release, do not expose only Pi-native responses. Public customers often want to keep their existing SDKs and change only:

```txt
baseURL = "https://router.dari.ai/api/v1"
apiKey = "..."
```

Recommended MVP surfaces:

```txt
POST /api/v1/chat/completions
  OpenAI/OpenRouter-compatible ingress and egress

GET /api/v1/models
  public and virtual model list
```

OpenAI/OpenRouter-compatible ingress should convert requests into Pi-native internal requests.

Hold public Pi-native endpoints until later unless agent-host integration needs them. The initial product target is OpenAI/OpenRouter-compatible migration with Pi as the internal execution shape.

## Shared Router Core Components

### Auth

Validates caller identity and access.

Tracks:

- API key
- organization
- allowed models
- credit state
- BYOK versus Dari-managed key
- spending/rate limits

### Model Registry and Virtual Model Resolution

Maps public model names to concrete providers/models or routing policies.

Examples:

```txt
openai/gpt-5.5 -> direct OpenAI or OpenRouter, depending policy
anthropic/claude-sonnet-4.5 -> direct Anthropic or OpenRouter
dari/code-fast -> virtual model resolved by router policy
dari/agent-default -> default model for Dari agents
```

The current concrete model list is generated from pi-ai's chat model catalog into `app/generated/models.json`. Public slugs use the Pi-style `provider/model_id` shape, including `openrouter/<openrouter-model-id>` for OpenRouter-backed models. The `/models` endpoint returns OpenAI-compatible basics plus Dari/Pi capability metadata: name, provider, native model id, pi-ai API adapter, text/image input support, reasoning flag, supported reasoning levels, context window, max tokens, and pricing.

Reasoning is model-conditional. Public requests may set `reasoning_effort` to `minimal`, `low`, `medium`, `high`, or `xhigh` only when the selected model lists that value in `reasoning_levels`. `off` is returned as capability metadata only; callers omit `reasoning_effort` to request no explicit reasoning. If a model's `reasoning_levels` does not include `off`, the router rejects requests that omit `reasoning_effort`.

Callers should pass the `/models` entry's `id` field as the chat completion `model`.

Example direct-provider model:

```json
{
  "id": "anthropic/claude-sonnet-4-5",
  "provider": "anthropic",
  "model_id": "claude-sonnet-4-5",
  "owned_by": "anthropic"
}
```

Use it as:

```json
{
  "model": "anthropic/claude-sonnet-4-5",
  "messages": [{ "role": "user", "content": "hello" }]
}
```

Example OpenRouter-backed model:

```json
{
  "id": "openrouter/anthropic/claude-3-haiku",
  "provider": "openrouter",
  "model_id": "anthropic/claude-3-haiku",
  "owned_by": "anthropic"
}
```

Use it as:

```json
{
  "model": "openrouter/anthropic/claude-3-haiku",
  "messages": [{ "role": "user", "content": "hello" }]
}
```

Field meanings:

```txt
id        public Dari router model slug; pass this in chat/completions
provider  execution provider the router calls
model_id  native model id sent to that provider
owned_by  upstream model owner/vendor
```

### Request Normalization

Converts ingress-specific input into the internal request shape:

```ts
{
  requestId: string;
  organizationId: string;
  requestedModel: string;
  context: Context;
  options: StreamOptions;
  metadata: Record<string, unknown>;
}
```

### Routing Policy

Chooses what should actually run.

Examples:

- short low-risk task -> cheaper model
- long coding task -> stronger coding model
- image input -> model that supports image input
- structured output required -> provider/model that supports response schemas
- provider 429/500 -> fallback route
- enterprise policy requires no data retention -> ZDR route only

The router should also support a first-class routing-model path: a Dari-owned selector model can choose exactly one model from an effective candidate list before execution. The effective list is constrained by caller-provided candidates, org/model allowlists, provider-key availability, and request capabilities. See [Service structure](./service-structure.md).

### Provider Selection

Turns a route decision into a concrete `pi-ai` model.

Examples:

```ts
{
  provider: "openai",
  model: "gpt-5.5",
  api: "openai-responses"
}
```

```ts
{
  provider: "openrouter",
  model: "anthropic/claude-sonnet-4.5",
  api: "openai-completions"
}
```

### Billing and Usage

Records raw usage and billable usage.

Track:

- input tokens
- output tokens
- cache-read tokens
- cache-write tokens
- selected provider
- selected model
- selected API family
- upstream cost
- billable customer cost
- managed key versus BYOK

### Observability and Eval Traces

Record enough data to debug routing quality and train/evaluate routing policies later.

Track:

- request id
- organization id
- requested model
- selected provider/model
- routing policy version
- routing reason
- latency
- error/fallback path
- final stop reason
- usage/cost
- task/session metadata
- sampled normalized request/response if allowed

This is important for future evals and model routing. The first version does not need a sophisticated learned router, but it should capture the data needed to build one.

### Fallback and Retry

Retries and fallbacks need to be deliberate because streaming can expose partial output to the client.

Safer cases:

- retry before any response bytes are sent
- fallback before tool calls are exposed
- retry transient 429/500

Riskier cases:

- fallback after partial text was streamed
- fallback after a tool call was streamed
- retry non-idempotent provider behavior

### Execution

Calls `pi-ai`.

For simple use:

```ts
const stream = streamSimple(selectedModel, context, options);
```

For provider-specific options:

```ts
const stream = stream(selectedModel, context, options);
```

Agent-host currently uses lower-level provider execution because steppable Pi emits full provider request JSON and the host injects callbacks such as `onPayload`.

### Response Adaptation

Converts Pi output back to the caller's expected wire format.

Non-streaming OpenAI-compatible shape:

```txt
Pi final AssistantMessage
  -> chat.completion JSON
  -> choices[0].message.content
  -> choices[0].message.tool_calls
  -> usage
  -> finish_reason
```

Streaming OpenAI-compatible shape:

```txt
Pi text_delta      -> choices[0].delta.content
Pi toolcall_start  -> choices[0].delta.tool_calls[].function.name
Pi toolcall_delta  -> choices[0].delta.tool_calls[].function.arguments
Pi done            -> final finish_reason chunk + [DONE]
Pi error           -> OpenAI-compatible error payload
```

Pi has richer events than OpenAI chat completions, especially thinking events. For OpenAI-compatible egress, thinking should either be omitted from public chunks, exposed through a compatible reasoning extension if explicitly supported, or retained only in internal traces.

## Current Agent-Host Context

Agent-host today runs Pi through a steppable runtime:

```txt
Temporal workflow
  -> sandboxed Pi steppable process
  -> nextAction: call_llm / call_tool / wait_for_user
  -> host executes LLM/tool activity
  -> result fed back into Pi
```

Current provider execution shape:

```txt
agent-host -> pi-ai -> OpenRouter/OpenAI/Anthropic
```

Future shape:

```txt
agent-host -> Dari router -> pi-ai -> provider
```

The router should be standalone first. Later, agent-host can call it for provider execution without the router depending on agent-host internals.

## Why This Exists

OpenRouter already consolidates many providers behind OpenAI-compatible chat completions. That is useful, but it does not give Dari ownership of:

- routing policy
- eval traces
- managed key policy
- customer billing
- model allowlists
- provider fallback
- agent/session-aware routing
- Pi-native request/response semantics

The router is a service boundary: the controlled line between Dari products/customers and upstream model providers.

Instead of every product calling providers directly, they call the router. The router owns auth, billing, logs, route selection, fallbacks, and provider credentials.

## Competitive Context

Factory Router validates this category: coding-agent work benefits from task/session-level model selection. The risk is building a commodity proxy. The better wedge is:

```txt
Pi-native model execution and routing for agents,
with OpenAI/OpenRouter-compatible public ingress.
```

The first release does not need perfect routing. It needs correct traces and policy hooks so routing can improve over time.

## pi-ai Facts and Quirks

### OpenRouter API Family

In the current `pi-ai` model catalog:

```txt
OpenRouter chat models  -> api: "openai-completions"
OpenRouter image models -> api: "openrouter-images"
```

OpenRouter chat models do not use `openai-responses`.

Direct OpenAI models use `api: "openai-responses"` in the catalog. The same OpenAI model through OpenRouter uses `api: "openai-completions"`.

Example:

```txt
provider=openai,     model=gpt-5.5        -> openai-responses
provider=openrouter, model=openai/gpt-5.5 -> openai-completions
```

### OpenAI-Compatible Does Not Mean Direct OpenAI

`openai-completions` means "OpenAI-compatible Chat Completions API shape." It is used for OpenRouter and many other compatible providers.

`openai-responses` means OpenAI's newer Responses API shape.

These are different upstream API families with different request fields, stream events, reasoning behavior, and structured-output fields.

### Pi Context

Pi `Context` is the normalized conversation input:

```ts
interface Context {
  systemPrompt?: string;
  messages: Message[];
  tools?: Tool[];
}
```

Message types include:

- user
- assistant
- toolResult

Assistant content blocks include:

- text
- thinking
- toolCall

User/tool-result content can include:

- text
- image

### Assistant Message Event Stream

`pi-ai` normalizes provider streams into `AssistantMessageEventStream`.

Events include:

- `start`
- `text_start`
- `text_delta`
- `text_end`
- `thinking_start`
- `thinking_delta`
- `thinking_end`
- `toolcall_start`
- `toolcall_delta`
- `toolcall_end`
- `done`
- `error`

This lets the router handle one internal stream format even when providers stream differently.

### streamSimple and completeSimple

`streamSimple(model, context, options)` returns a normalized Pi assistant event stream.

`completeSimple(model, context, options)` waits for the final assistant message.

Equivalent non-streaming pattern:

```ts
const stream = streamSimple(model, context, options);
const message = await stream.result();
```

Use lower-level `stream`/`complete` when provider-specific options are needed.

### Provider Options Are Not Automatically Forwarded

`ProviderStreamOptions` is typed as `StreamOptions & Record<string, unknown>`, but provider adapters only read the fields they implement.

Extra fields in options are not automatically copied into upstream payloads.

For unsupported upstream fields, use one of:

- add a first-class Pi option
- use `onPayload` to mutate the upstream payload
- use a deliberate compatibility passthrough mode
- reject the request clearly

### onPayload

`onPayload` is currently the main escape hatch.

It lets callers inspect or replace the exact provider payload before send.

This can support compatibility fields that Pi does not model yet, such as OpenAI/OpenRouter `response_format`.

Example for OpenAI-compatible chat completions:

```ts
await complete(model, context, {
  onPayload: (payload) => ({
    ...(payload as Record<string, unknown>),
    response_format: {
      type: "json_schema",
      json_schema: {
        name: "result",
        schema,
        strict: true,
      },
    },
  }),
});
```

### Structured Output

Pi supports structured tool arguments today through `Tool.parameters`.

Pi does not currently expose structured final assistant output as a first-class normalized option.

OpenAI-compatible Chat Completions uses:

```json
{
  "response_format": {
    "type": "json_schema",
    "json_schema": {
      "name": "result",
      "schema": {},
      "strict": true
    }
  }
}
```

OpenAI Responses uses:

```json
{
  "text": {
    "format": {
      "type": "json_schema",
      "name": "result",
      "schema": {},
      "strict": true
    }
  }
}
```

For MVP:

- preserve OpenAI/OpenRouter `response_format` for OpenAI-compatible upstreams with `onPayload`
- translate to `text.format` for direct OpenAI Responses if needed
- reject or reroute when selected provider does not support structured output

Longer term, add a first-class Pi option:

```ts
responseFormat?: {
  type: "json_schema" | "json_object" | "text";
  name?: string;
  schema?: Record<string, unknown>;
  strict?: boolean;
}
```

Then provider adapters can encode it correctly.

### Logprobs

OpenAI Chat Completions supports `logprobs` and `top_logprobs`.

Pi does not currently normalize token-level log probabilities in assistant messages or stream events.

For MVP, do not support this unless there is a concrete customer requirement. If present:

- pass through only for same-format OpenAI/OpenRouter-compatible upstreams, or
- reject clearly

### Response Formats

OpenAI `response_format` and OpenAI Responses `text.format` are not the same field.

The router should not treat these as generic JSON copied blindly across providers. It should map based on selected upstream API family.

### OpenRouter Provider Routing Options

OpenRouter supports request-level provider routing fields under `provider`, such as:

- `allow_fallbacks`
- `require_parameters`
- `data_collection`
- `zdr`
- `order`
- `only`
- `ignore`
- `quantizations`
- `sort`
- `max_price`

`pi-ai` has an `OpenRouterRouting` type and can attach routing preferences from model compatibility metadata when the model base URL is OpenRouter.

For public router ingress, decide whether OpenRouter `provider` means:

1. compatibility hint accepted by Dari router, or
2. ignored because Dari owns routing, or
3. rejected unless passthrough mode is enabled.

For MVP, support only the subset tied to a real use case. Do not silently drop enterprise-relevant fields like `zdr` or `data_collection`.

### Cache Controls

Cache controls are provider hints that mark stable prompt content as cacheable.

Pi exposes:

- `cacheRetention`
- `sessionId`

Adapters map those into provider-specific fields:

- OpenAI prompt cache key/retention
- Anthropic-style `cache_control`
- OpenRouter Anthropic-compatible cache markers
- session-affinity headers for providers that benefit from sticky routing

For router logging, record cache-read and cache-write usage separately. Cache behavior affects both cost and routing quality.

Routing implications to consider:

- a long-running agent session may benefit from staying sticky to a provider/model with a warm cache
- switching providers/models can lose cache savings even when the new model has a lower sticker price
- short one-off public requests may not benefit much from cache-aware routing
- upstream cache reporting may be incomplete, so policy should not assume every provider reports cache usage equally
- cache-aware routing is an optimization path, not a requirement for the first working service

### Multi-Provider Tool Behavior

Tool APIs differ across providers. Pi normalizes a lot of this.

Differences include:

- tool schema shape
- strict schema support
- `tool_choice` support
- tool call ID limits
- whether assistant messages can have `null` content
- whether tool result messages need a `name`
- whether a user message can directly follow tool results
- whether prior tool history requires sending `tools: []`
- whether tool call arguments stream incrementally
- whether images in tool results are supported

This is one reason Pi-native execution is valuable. The router should avoid reimplementing this provider cleanup outside `pi-ai`.

### Thinking and Reasoning

Pi has normalized thinking blocks and reasoning options through `streamSimple`.

Provider-specific mappings differ:

- OpenAI-compatible providers may use `reasoning_effort`
- OpenRouter uses nested `reasoning`
- some providers use `thinking`
- some providers require thinking to be replayed as text
- OpenAI Responses can include encrypted reasoning content for continuity

OpenAI-compatible public egress may not have a clean place for Pi thinking blocks. For public chat completions, thinking should usually be hidden or exposed only via explicit compatible extensions.

### Images

Pi user and tool-result content can include image blocks.

OpenAI-compatible chat completions encode images as content parts with `image_url` data URLs.
The MVP supports base64 `data:image/...;base64,...` image URLs and rejects remote `http://` or `https://` image URLs until a hardened server-side fetcher is added.
If a request includes image input for a text-only model, the router rejects the request before provider execution.

OpenRouter image-generation models are separate from chat models and use `openrouter-images`, not `openai-completions`.

### Errors

Pi streams terminate with either:

- `done` plus final assistant message
- `error` plus final assistant message with `stopReason: "error"` or `"aborted"`

Public response adapters need to map these into the caller's expected error format.

Do not leak raw provider errors if they may contain sensitive upstream metadata.

## MVP Recommendation

This is a possible MVP shape, not committed scope.

Build the standalone router with:

- Supabase-backed dashboard auth
- router API-key auth for inference calls
- shared agent-host `users` rows for identity registration
- routing-owned API key, generation, and provider-call tables
- `POST /api/v1/chat/completions`
- `GET /api/v1/models`
- direct model selection
- pi-ai execution
- streaming and non-streaming paths
- usage logging
- selected provider/model logging
- clear unsupported-field errors

Support in OpenAI/OpenRouter-compatible ingress:

- `model`
- `messages`
- `stream`
- `temperature`
- `max_tokens`
- `max_completion_tokens`
- `tools`
- `tool_choice`
- `response_format` for OpenAI-compatible upstreams
- usage
- OpenAI-compatible SSE chunks
- OpenAI-compatible error shape

Defer unless needed:

- public Pi-native endpoints
- Anthropic-compatible ingress
- OpenAI Responses-compatible ingress/egress
- full OpenRouter provider routing semantics
- fallback model lists
- virtual `dari/*` model aliases
- `logprobs`
- audio
- multimodal output
- complex policy DSL
- learned router
- provider-key vault

## Compatibility Modes

Prefer Pi-normalized execution as the core path:

```txt
external request -> Pi request -> pi-ai -> Pi stream -> external response
```

Add compatibility passthrough only as a deliberate mode:

```txt
external OpenAI-compatible request -> same-format upstream -> raw upstream response
```

Passthrough is reasonable when all are true:

- ingress is OpenAI-compatible
- selected upstream is OpenAI/OpenRouter-compatible
- request needs exact upstream wire behavior
- no cross-provider fallback is required
- no Pi-native trace detail is required for that request

Do not make passthrough the core architecture, because it weakens routing, eval traces, provider portability, and future agent-host integration.

## Data to Capture From Day One

This section is a checklist of useful signals, not a requirement that every field must be stored in the first version.

For future evals and model routing, capture:

- request id
- organization id
- caller type
- requested model
- selected provider
- selected model
- selected API family
- routing policy version
- routing reason
- context length
- tools present
- images present
- structured output requested
- thinking/reasoning requested
- latency
- retry/fallback attempts
- provider error class
- usage
- cost
- final stop reason
- optional task/session metadata

This is what enables later routing like:

```txt
For repeated task type X with short context and low risk,
weaker model Y passes evals often enough to save cost.
Escalate to frontier model Z when failure signals appear.
```

## Current Decisions

- Add `responseFormat`, `stop`, `topP`, and `frequencyPenalty` to `pi-ai` as first-class options.
- Treat OpenRouter `provider` routing fields as later compatibility work, not core MVP.
- Use Pi-style public model slugs instead of forcing exact OpenRouter slug compatibility.
- Support BYOK in the first public release through separate Dari router keys and per-request provider keys.
- Do not add a Dari provider-service fee initially; use the Dari key for auth, tracking, and coarse limits.
- Use the existing Supabase identity, but do not call agent-host `/v1/me/bootstrap` for routing-only users.
- Use agent-host `/v1/auth/userinfo` or equivalent lightweight JWT verification for routing login.
- Store routing data in separate tables in the existing agent-host Postgres setup for MVP.
- Deploy on GCP/Cloud Run through Terraform and existing GitHub Actions patterns.
- Put request-field policy in typed source code first, not YAML or database config.

## Remaining Open Questions

- What usage/cost source is authoritative when upstream reports incomplete usage?
- Which traces can be stored for enterprise customers with stricter retention requirements?
- Where should policy evaluation live: router service only, or later exposed to Pi agents as a model-selection tool?
- Should OpenRouter `provider` routing fields be rejected entirely in MVP, or accepted only as documented no-op/deferred fields?
- What exact model metadata should `GET /api/v1/models` return beyond id/capabilities/supported parameters?
