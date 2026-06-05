# Payload Option Decisions

This document tracks the request fields, provider features, and payload options considered for the Dari routing service.

It is a planning note, not a final implementation contract. The goal is to keep the MVP surface explicit so we do not accidentally build an unbounded OpenRouter clone.

## Summary

The proposed first version is:

```txt
OpenAI/OpenRouter-compatible chat-completions ingress
+ shared routing core
+ pi-ai execution
+ SSE output
```

The router should normalize public requests into a Pi-shaped internal request, then call `pi-ai`.

The first implementation should support the common OpenAI-ish fields that map cleanly to Pi/provider execution. OpenRouter-specific features that require server-side agents, plugins, provider marketplaces, or multimodal output should be explicitly deferred.

## Currently In Pi

These are already represented in `pi-ai` directly or through existing provider adapter options.

| Feature | Pi shape | Notes |
| --- | --- | --- |
| Model identity | `Model` with `id`, `api`, `provider` | `api` selects the adapter family. `provider` is catalog/vendor identity. |
| Provider API families | `KnownApi` | Includes `openai-completions`, `openai-responses`, `anthropic-messages`, `bedrock-converse-stream`, `google-generative-ai`, `google-vertex`, `mistral-conversations`, etc. |
| Conversation input | `Context` | `systemPrompt`, `messages`, `tools`. |
| User messages | Pi `Message` | Supports text and image content. |
| Assistant history | Pi assistant messages | Supports text, thinking, and tool-call blocks. |
| Tool results | Pi tool-result messages | Used to continue tool loops. |
| Tool definitions | `Tool` | Includes JSON-schema-like tool parameters. |
| Tool choice | Provider-specific options | Already exposed in several adapters, but not a universal `StreamOptions` field. |
| Streaming | `AssistantMessageEventStream` | Normalizes provider streams into `text_*`, `thinking_*`, `toolcall_*`, `done`, and `error` events. |
| Non-streaming | `completeSimple` or `stream.result()` | Non-streaming waits for final assistant message. |
| Temperature | `StreamOptions.temperature` | Mapped by major providers where supported. |
| Max output tokens | `StreamOptions.maxTokens` | Mapped to provider-specific token limit fields. |
| Abort | `StreamOptions.signal` | Request cancellation. |
| BYOK/provider key | `StreamOptions.apiKey` | Caller can supply the upstream provider key. Router may manage this separately. |
| Session hints | `StreamOptions.sessionId` | Used by providers that support session-aware behavior. Useful for cache affinity later. |
| Cache retention hint | `StreamOptions.cacheRetention` | Provider adapters map this differently by provider. |
| Transport | `StreamOptions.transport` | Used by providers with multiple transport modes. |
| Provider payload hook | `StreamOptions.onPayload` | Escape hatch to inspect or replace upstream payload before send. |
| Provider response hook | `StreamOptions.onResponse` | Hook after HTTP response headers arrive. |
| Custom headers | `StreamOptions.headers` | Provider-aware header injection. |
| Timeout and retries | `timeoutMs`, `maxRetries`, `maxRetryDelayMs` | Existing transport controls. |
| Metadata | `StreamOptions.metadata` | Providers extract fields they understand. |
| Usage | Pi `usage` | Tracks input, output, cache read, cache write, total tokens, and estimated cost. |
| Thinking/reasoning blocks | Pi assistant content blocks | Pi can preserve reasoning/thinking blocks when providers emit them. |

## Add To Pi

These are good candidates for first-class `pi-ai` options because they are common, useful for OpenAI/OpenRouter compatibility, and do not require changing Pi's stream event model.

| Proposed Pi option | OpenAI/OpenRouter field | Why add | Stream impact |
| --- | --- | --- | --- |
| `stop?: string | string[]` | `stop` | Common generation control. Needed by many clients. | No new event shape. Provider stop reason still maps to Pi `stop`, `length`, `toolUse`, or `error`. |
| `topP?: number` | `top_p` | Common sampling control. | No stream impact. |
| `frequencyPenalty?: number` | `frequency_penalty` | Common OpenAI-compatible sampling control. | No stream impact. |
| `responseFormat?: ResponseFormat` | `response_format` or Responses `text.format` | Needed for structured final assistant output. Related to Pi issue for structured output. | No new stream event shape if final output is text JSON. Needs schema-aware request mapping. |

Suggested `responseFormat` categories:

| Format | Support target |
| --- | --- |
| Text/default | All providers. |
| JSON object | Providers that support JSON mode or equivalent prompting/schema controls. |
| JSON schema | Providers that support native schema-constrained final output. |

Do not treat `responseFormat` as a generic raw pass-through. It affects route selection and correctness. If strict structured output is required, route only to provider/model paths that support it or reject clearly.

## Add To Router, Not Pi

These fields matter for public routing service behavior, but should not be generic `pi-ai` execution options.

| Router field | Source field | Why router-owned |
| --- | --- | --- |
| `requestId` | Generated by router | Correlates inbound request, logs, stream, billing, and provider calls. |
| `providerCallId` | Generated per upstream attempt | One inbound request can produce multiple provider attempts due to retry/fallback. |
| Customer API key | `Authorization` | Authenticates customer to Dari router. Separate from upstream BYOK provider key. |
| BYOK credential reference | Router key-management field | Resolves which provider key to use without exposing it in every request body. |
| `model` | OpenAI/OpenRouter `model` | Public requested model or virtual model. Router resolves to a concrete Pi model. |
| `models` | OpenRouter fallback list | Router policy feature. It is not a provider payload field. |
| Provider filters | OpenRouter `provider.only`, `provider.ignore`, `provider.order` | Route selection, not model execution. |
| Fallback policy | `provider.allow_fallbacks` | Controls retry/fallback behavior. |
| Parameter strictness | `provider.require_parameters` | Router needs this to decide whether to reject or reroute if a field is unsupported. |
| Data policy | `provider.data_collection`, `provider.zdr` | Enterprise route eligibility. |
| Price policy | `provider.max_price`, cost caps | Router selection and billing. |
| Latency/throughput policy | `provider.sort`, latency/throughput hints | Router selection. |
| `stream` | OpenAI `stream` | Determines HTTP response adapter, not provider execution by itself. |
| `stream_options.include_usage` | OpenAI/OpenRouter | Response adapter and usage accounting concern. |
| `metadata` | OpenAI/OpenRouter metadata | Store on request/trace. Only forward provider-safe fields intentionally. |
| `user` | OpenAI user field | Abuse/accounting identifier. Do not blindly forward to all providers. |
| `session_id` | OpenRouter/session header | Router grouping, cache affinity, and agent session correlation. Can also map to Pi `sessionId`. |
| Trace fields | OpenRouter `trace` | Observability and eval trace metadata. |
| Route debug metadata | OpenRouter metadata opt-in | Public response/debug surface owned by router. |

## Conditional Or Deferred Pi Options

These were considered but should not be added globally yet.

| Field | Decision | Reason |
| --- | --- | --- |
| `parallelToolCalls?: boolean` | Conditional/router policy first, not universal Pi option yet | Pi's event stream can represent multiple tool calls, but provider semantics differ and OpenAI Responses parser should be hardened before broad support. |
| `presencePenalty?: number` | Defer | Similar to `frequencyPenalty`, but less necessary for MVP. Add later if customer traffic requires it. |
| `seed?: number` | Defer or best-effort router field | Provider determinism is not guaranteed. Could be accepted as best-effort for OpenAI-compatible routes. |
| `logitBias?: Record<string, number>` | Defer/provider-specific | Token IDs are provider/model tokenizer-specific. |
| `logprobs?: boolean` and `topLogprobs?: number` | Defer | Pi does not normalize token-level logprob output today. |
| `topK`, `minP`, `topA`, `repetitionPenalty` | Defer/provider-family pass-through | OpenRouter documents these in places, but support is provider-specific and not core OpenAI ChatRequest. |
| `serviceTier` | Router/account policy later | Provider billing/account tier concept. |
| `store` | Exclude initially | Stored-completions feature is not needed for stateless routing MVP. |

## Parallel Tool Calls Decision

Pi's stream format can represent parallel tool calls because each block has a `contentIndex`:

```txt
toolcall_start contentIndex=1
toolcall_delta contentIndex=1
toolcall_start contentIndex=2
toolcall_delta contentIndex=2
toolcall_end   contentIndex=1
toolcall_end   contentIndex=2
```

The compatibility risk is adapter-specific.

| API adapter | Current decision |
| --- | --- |
| `openai-completions` | Safe to support. Adapter tracks tool calls by stream index and id. This covers OpenRouter-style chat completions. |
| `mistral-conversations` | Safe to support. Adapter tracks by call id plus index. |
| `anthropic-messages` | Support disable-only if mapped to Anthropic's inverse parallel-tool-use control. |
| `google-generative-ai` | Do not expose as exact generic boolean yet. Google emits complete function-call parts rather than OpenAI-style partial tool-call streams. |
| `google-vertex` | Same as Google Generative AI. |
| `bedrock-converse-stream` | No generic request flag. Do not expose initially. |
| `openai-responses` | Hold until parser is keyed by output item/call id or covered by regression tests. |
| `azure-openai-responses` | Same as OpenAI Responses. |
| `openai-codex-responses` | Same parser concern. Codex currently sends `parallel_tool_calls: true`, but broad public support should wait for parser hardening. |

Router policy:

```txt
parallel_tool_calls absent -> do nothing
parallel_tool_calls true   -> allow only for supported API adapters
parallel_tool_calls false  -> map only where provider has a real disable control
unsupported adapter        -> reject if require_parameters is true, otherwise ignore only if documented
```

## Provider/API Support Targets

Support is primarily by `api`, not by `provider`.

For example, OpenRouter chat models use `api: "openai-completions"`, so they get the OpenAI-compatible chat-completions adapter behavior.

| API adapter | Existing Pi support | Add first | Hold/defer |
| --- | --- | --- | --- |
| `openai-completions` | `temperature`, `maxTokens`, `toolChoice`, tools, streaming, usage | `stop`, `topP`, `frequencyPenalty`, `responseFormat`, conditional `parallelToolCalls` | `logprobs`, `logitBias`, provider-specific sampling extras |
| `openai-responses` | `temperature`, `maxTokens`, tools, reasoning, streaming, usage | `stop`, `responseFormat` mapped to `text.format` | `parallelToolCalls` until parser hardening, logprobs-like fields |
| `azure-openai-responses` | Similar to OpenAI Responses | `stop`, `responseFormat` if Azure endpoint supports it | Same Responses parser concerns |
| `openai-codex-responses` | Codex-specific Responses execution | Keep internal behavior | Public generic controls should be conservative |
| `anthropic-messages` | `temperature`, `maxTokens`, `toolChoice`, thinking, cache controls, streaming | `stop`, `topP`, schema-related response support if provider-native path is clear | `frequencyPenalty`, exact OpenAI JSON-mode semantics |
| `bedrock-converse-stream` | `temperature`, `maxTokens`, `toolChoice`, thinking/cache where model supports it | `stop`, `topP` if Converse field support is clean | Generic frequency penalty, generic response format, parallel tool flag |
| `google-generative-ai` | `temperature`, `maxTokens`, `toolChoice`, tools, streaming | `stop`, `topP`, response schema mapping | Exact `parallel_tool_calls`, OpenAI-style penalties unless verified |
| `google-vertex` | Similar to Google Generative AI | `stop`, `topP`, response schema mapping | Same as Google Generative AI |
| `mistral-conversations` | `temperature`, `maxTokens`, `toolChoice`, tools, streaming | `stop`, `topP`, `frequencyPenalty`, `responseFormat`, conditional `parallelToolCalls` | OpenRouter-only server/plugin behavior |

## Feature Support Tracking Matrix

As the four first `pi-ai` options are implemented, keep this matrix current. The router should use this table or an equivalent config file to decide whether a field is mapped, rejected, or treated as best effort for a selected API adapter.

Status values:

```txt
yes         mapped and covered by tests
conditional supported only for specific models/provider settings
no          known unsupported; reject when requested strictly
unknown     do not advertise; verify before enabling
```

Initial tracking target:

| API adapter | `stop` | `topP` | `frequencyPenalty` | `responseFormat: json_object` | `responseFormat: json_schema` | `parallel_tool_calls` |
| --- | --- | --- | --- | --- | --- | --- |
| `openai-completions` | unknown | unknown | unknown | unknown | unknown | conditional |
| `openai-responses` | unknown | unknown | no/unknown | unknown | unknown | no/hold |
| `azure-openai-responses` | unknown | unknown | no/unknown | unknown | unknown | no/hold |
| `openai-codex-responses` | no/hold | no/hold | no/hold | no/hold | no/hold | no/hold |
| `anthropic-messages` | unknown | unknown | no | unknown | unknown | conditional |
| `bedrock-converse-stream` | unknown | unknown | no | unknown | unknown | no |
| `google-generative-ai` | unknown | unknown | no/unknown | unknown | unknown | no/hold |
| `google-vertex` | unknown | unknown | no/unknown | unknown | unknown | no/hold |
| `mistral-conversations` | unknown | unknown | unknown | unknown | unknown | conditional |

Before public release, replace `unknown` with tested `yes`, `conditional`, or `no`.

Current router implementation status:

- `tools` is accepted for OpenAI-compatible function tools and mapped into Pi `Context.tools`.
- `tool_choice`, `stop`, `top_p`, `frequency_penalty`, and `response_format` are accepted only when the selected Pi API adapter can honor the requested behavior.
- `parallel_tool_calls` remains rejected until provider stream compatibility is hardened.
- Provider/API capability checks are centralized in `app/core/chat_feature_policy.py` so direct execution and virtual-router candidate filtering use the same compatibility decisions.
- OpenRouter server/plugin tools are rejected because they are not Pi function tools.
- Strict tool schemas are rejected for now; strict structured output through `response_format.json_schema.strict` is allowed when the selected adapter supports schema output.

Default compatibility policy:

- fail loudly for unsupported behavior-changing fields
- do not silently accept fields that affect output guarantees, sampling, tool behavior, or structured-output correctness
- include the rejected field, selected model, and selected Pi API adapter in the error
- add warning/compatibility-mode behavior later only if the product explicitly needs OpenRouter-style permissiveness

Request size policy:

- enforce raw request body size before JSON validation
- use `413 request_too_large` for body, text, image, tool, metadata, and routing size failures
- default raw request body cap: 16 MiB
- default aggregate message text cap: 1 MiB
- default decoded data URL image cap: 5 MiB
- default serialized `tools` cap: 512 KiB
- default serialized `routing` options cap: 128 KiB
- copy OpenAI/OpenRouter metadata limits: 16 pairs, 64-character keys, 512-character string values
- keep caps environment-configurable so production can loosen them if real agent workloads need larger payloads

Future `dari/routing` candidate policy:

- The routing path is selected only when `model` is a known Dari-owned virtual routing model slug. If `routing` is present with a concrete model, reject the request.
- Treat requested fields as route constraints before asking a routing model or executing a candidate.
- If a request includes `response_format`, `tool_choice`, `top_p`, `frequency_penalty`, or `stop`, the effective candidate list should be filtered to models/API adapters that can satisfy those fields.
- If no candidate can satisfy the requested fields, reject before provider execution instead of picking a model that would ignore the option.
- Routing-model prompts should see only the filtered compatible candidate list for the MVP. Keep the selector prompt simple: deterministic recent conversation window, optional `routing.instructions`, and available models.
- The recent conversation window is only the current user message when no previous history exists. Otherwise, it is the previous user message, assistant response to that previous user message, and current user message.
- Request-feature summaries, excluded-candidate reasons, eval evidence, and other richer routing signals are later routing-intelligence inputs, not MVP selector prompt fields.

Failure policy:

- if a requested field is `yes`, map it
- if `conditional`, map only when the selected model/provider capability matches
- if `no`, reject clearly
- if `unknown`, reject for public requests until tested

`provider.require_parameters` should be added near-term because this matrix is only useful if callers can ask for strict behavior. OpenRouter defaults this field to `false`; in that mode, providers that do not support every requested parameter can still receive the request and ignore unsupported parameters. When `provider.require_parameters` is `true`, OpenRouter restricts routing to providers that support all request parameters.

For Dari Router, use the same concept but prefer clearer failures while the service is young:

- `require_parameters: true`: every semantically important requested field must be supported by the selected API adapter/model, otherwise reject before the provider call or reroute if fallback/routing policy is enabled.
- `require_parameters: false` or absent: unsupported fields may be ignored only when the field is documented as harmless compatibility metadata or documented degradation. Do not silently ignore fields that change output guarantees, such as strict structured output, tool behavior, logprobs, or sampling controls.
- response errors should name the unsupported field, selected model, selected API adapter, and whether `require_parameters` caused the rejection.

## OpenAI/OpenRouter-Compatible Ingress MVP

For `POST /api/v1/chat/completions`, support these request fields first.

| Field | Internal handling |
| --- | --- |
| `model` | Resolve to concrete Pi model or virtual route. |
| `messages` | Convert to Pi `Context.messages` plus `systemPrompt` where appropriate. |
| `stream` | Select SSE streaming versus buffered response adapter. |
| `temperature` | Pi `temperature`. |
| `max_tokens`, `max_completion_tokens` | Pi `maxTokens`. |
| `stop` | New Pi `stop`. |
| `top_p` | New Pi `topP`. |
| `frequency_penalty` | New Pi `frequencyPenalty` where supported. |
| `tools` | Convert user-defined function tools to Pi `Tool`. |
| `tool_choice` | Convert to adapter-supported tool choice where possible. |
| `parallel_tool_calls` | Rejected in MVP. Defer until provider stream behavior is hardened. |
| `response_format` | New Pi `responseFormat`; route or reject if unsupported. |
| `reasoning`, `reasoning_effort` | Map to Pi/provider reasoning controls where possible. |
| `metadata`, `user` | Router metadata and abuse/accounting fields. |
| `stream_options.include_usage` | Response adapter/usage behavior. |

MVP endpoint decision:

- implement `POST /api/v1/chat/completions` first
- implement `GET /api/v1/models` first
- hold Pi-native public endpoints until later unless agent-host integration needs them
- use Pi-style public model slugs instead of forcing exact OpenRouter slug compatibility
- keep request/response behavior OpenAI/OpenRouter-compatible enough for common SDK migration

Current code-supported field subset:

| Field | Status |
| --- | --- |
| `model` | Supported for direct Pi-style provider/model slugs in the public routing catalog. Unknown slugs fail with `unsupported_model`. |
| `messages` | Supported for text messages, system prompt extraction, assistant tool-call history, tool-result history, and base64 `data:image/...;base64,...` image input. Malformed content parts, remote image URLs, audio, files, other unsupported modalities, and image input for text-only models fail loudly. |
| `stream` | Supported with OpenAI-compatible SSE output. |
| `temperature` | Supported through Pi options. |
| `max_tokens`, `max_completion_tokens` | Supported through Pi `maxTokens`. |
| `tools` | Pi supports `Context.tools`; OpenAI-compatible ingress still needs to convert request tool definitions into Pi tools. This should be MVP work. |
| `tool_choice` | Pi provider adapters support tool choice in several API families; OpenAI-compatible ingress still needs adapter-aware conversion. This should be MVP work. |
| `reasoning_effort` | Supported through Pi reasoning options where the selected model/provider honors it. |
| `metadata`, `user` | Accepted into router/Pi metadata. |
| `stream_options.include_usage` | Supported by emitting a final empty-choices usage chunk. |

Still rejected until `pi-ai` feature work or router policy work lands:

- `stop`
- `top_p`
- `frequency_penalty`
- `response_format`
- `parallel_tool_calls`
- OpenRouter provider routing, plugins, server tools, multimodal output controls, logprobs, and debug echo fields

Provider key header decision:

```txt
Authorization: Bearer <dari_router_api_key>
X-Dari-Provider-Api-Key: <upstream_provider_key>
```

This is the simplest BYOK MVP shape. It keeps the Dari API key separate from the upstream provider key and avoids putting provider secrets in the JSON body. Later, provider keys can be replaced or supplemented by credential references.

## Public Dashboard Auth

Use the same Supabase project/auth identity as agent-host and `dari-docs`, but do not call agent-host's full bootstrap endpoint for routing-only users.

Important distinction:

```txt
agent-host frontend login
  -> POST /v1/me/bootstrap
  -> upserts agent-host user
  -> ensures personal organization
  -> may seed agent-host onboarding/starter state

routing frontend login
  -> verify Supabase JWT through lightweight userinfo
  -> upsert the shared agent-host users row by Supabase subject
  -> create/list/revoke routing API keys
  -> do not create agent-host org/tutorial state
```

The useful existing primitive is agent-host:

```txt
GET /v1/auth/userinfo
```

That route verifies the Supabase user JWT and returns identity claims without bootstrapping an agent-host account. `dari-docs` uses this pattern: it accepts a Supabase/Dari session JWT, fetches userinfo from agent-host, and upserts only its own service-local user/token records.

Routing should follow that pattern.

Recommended split:

```txt
Shared:
  Supabase project
  agent-host users table for identity registration

Routing-owned:
  routing API keys
  routing generations
  routing provider calls
  routing usage views or rollups, if needed later
```

Do not reuse agent-host `organization_api_keys` for routing unless the product intentionally wants one key to access both surfaces. For public launch, separate router keys are safer and easier to revoke independently.

### Public Launch Login Surface

Manual API key provisioning is not appropriate for public launch.

Minimum launch dashboard:

- sign in with existing Supabase-backed Dari auth
- create/revoke router API keys
- display issued key once
- show basic usage/recent requests
- link to routing docs

Provider keys remain BYOK per request for the first version. A provider-key vault can be added later if customers need stored credentials.

## OpenRouter Fields Excluded From Generic MVP

These are intentionally excluded from the generic first version unless a specific customer requirement changes the scope.

| OpenRouter field/area | Decision | Reason |
| --- | --- | --- |
| Server tools: `openrouter:web_search`, `web_fetch`, `datetime`, `image_generation`, `chat_search_models` | Exclude initially | These require the router to become a server-side tool executor/agent loop. |
| `stop_server_tools_when` | Exclude initially | Only relevant if server tools are implemented. |
| Plugins: `web`, `web-fetch`, `file-parser`, `response-healing`, `context-compression`, `auto-router`, `pareto-router`, `fusion`, `moderation` | Exclude initially | These are OpenRouter product features, not simple provider payload options. Some may become Dari-native features later. |
| `modalities` for image/audio output | Exclude initially | MVP is text/tool streaming. |
| `audio`, audio output config | Exclude initially | Requires audio response adapter and provider/model support. |
| `image_config` and image output | Exclude initially | Separate image-generation/product surface. |
| Video/file input beyond images | Exclude initially | Requires parser/provider support and security policy. |
| `response_format.type = "grammar"` | Exclude initially | Provider-specific constrained decoding. |
| `response_format.type = "python"` | Exclude initially | Provider-specific behavior. |
| `logprobs`, `top_logprobs` | Exclude initially | Pi does not normalize token logprob output. |
| `logit_bias` | Exclude initially | Tokenizer-specific and hard to make provider-neutral. |
| `debug.echo_upstream_body` | Exclude initially | Can leak prompts, secrets, provider payloads. |
| Provider beta headers | Exclude or allowlist later | Unsafe as generic pass-through. |
| Provider-specific extras like `safe_prompt`, `raw_mode` | Exclude from generic path | Can be added as provider-family allowlisted pass-through later. |
| OpenRouter account/control-plane endpoints | Exclude from inference MVP | Keys, workspace, guardrails, activity, credits, and observability APIs need separate product decisions. |
| Responses API ingress `/responses` | Defer | Different request/stream shape from chat completions. Implement after chat surface is stable. |
| Anthropic Messages ingress `/messages` | Defer | Useful later for Anthropic-native clients, but not required for first OpenAI/OpenRouter swap target. |
| Embeddings/rerank/audio/video endpoints | Defer | Separate modalities and billing surfaces. |

## Unsupported Field Policy

The router should not silently accept semantically important unsupported fields.

Recommended policy:

| Condition | Behavior |
| --- | --- |
| Field is supported by selected API adapter | Map to Pi/provider payload. |
| Field is unsupported and `provider.require_parameters` is true | Reject before provider call. |
| Field is unsupported but harmless compatibility metadata | Accept and store or ignore with documentation. |
| Field is unsupported and changes output guarantees | Reject with a clear error. |
| Field is provider-specific but allowlisted for selected provider family | Pass through deliberately. |

This avoids a bad failure mode where the router accepts a strict schema, logprob request, or tool behavior flag, but the selected provider silently ignores it.

Implement request-field policy as typed source code in the router service first, not YAML or database config. Keep it near the API boundary so it drives validation, errors, docs, and tests.

Example policy categories:

```txt
supported
provider_conditional
accepted_metadata
ignored_compatibility
rejected
deferred
```

Example entries:

```txt
model                   supported
messages                supported
temperature             supported
response_format          provider_conditional
parallel_tool_calls      provider_conditional
metadata                 accepted_metadata
user                     accepted_metadata
logprobs                 rejected
debug.echo_upstream_body rejected
modalities               deferred/rejected for MVP
```

Each rejected or provider-conditional field should have one developer-facing error message in the policy config so behavior stays consistent.

Follow-up: revisit the deferred-field policy after the first `pi-ai` feature work lands. The current MVP policy can reject deferred fields globally, but that should become more specific over time:

- fields supported by Pi and all selected API adapters should move to `supported`
- fields supported only by some adapters should move to `provider_conditional`
- fields that Pi supports but the OpenAI-compatible ingress has not wired yet should be tracked separately from fields Pi cannot support
- rejected-field messages should explain whether the blocker is Pi support, adapter support, model capability, or router ingress wiring
- optional compatibility ignore/warning behavior should be considered only for harmless fields or explicit non-strict mode; behavior-changing fields should still fail clearly by default

## First Extension Set

Concrete first pass:

1. Add `stop`, `topP`, `frequencyPenalty`, and `responseFormat` to `pi-ai` options.
2. Add adapter mappings only where provider support is clear.
3. Add a router field policy table for accepted, rejected, ignored, and deferred OpenAI/OpenRouter fields.
4. Treat `parallel_tool_calls` as conditional in the router, not a universal Pi option.
5. Reject OpenRouter server tools, plugins, multimodal output, logprobs, and debug payload echo in the MVP.

## Public Launch Readiness

The four proposed `pi-ai` additions are useful, but they are not enough by themselves for public adoption.

They make the execution layer compatible with common OpenAI/OpenRouter generation controls. Public launch still needs the surrounding router API and operational surface.

Minimum public-launch surface:

| Area | Needed for adoption |
| --- | --- |
| API endpoint | OpenAI-compatible `POST /api/v1/chat/completions`. |
| Streaming | SSE with OpenAI-compatible `chat.completion.chunk` events and `[DONE]`. |
| Non-streaming | OpenAI-compatible `chat.completion` response. |
| Message conversion | Convert OpenAI/OpenRouter `messages` into Pi `Context`. |
| Tool calls | Support user-defined `tools` and `tool_choice`. |
| Structured output | Support `response_format` for `json_object` and `json_schema` where provider/model support exists. |
| Usage accounting | Return prompt/completion/total tokens and BYOK marker. |
| Auth and BYOK | Customer router API keys plus upstream provider credential handling. |
| Model discovery | `GET /api/v1/models` with public model aliases and supported parameter metadata. |
| Error policy | Clear errors for unsupported fields instead of silent partial compatibility. |
| Request tracing | `requestId`, `providerCallId`, selected provider/model, route reason, and upstream error details. |

Additional OpenRouter-compatibility fields that matter for migration:

| Field | Reason |
| --- | --- |
| `provider.require_parameters` | Needed so structured-output/tool/logprob callers can require exact support. |
| `provider.only`, `provider.ignore`, `provider.order` | Lets customers control provider routing. |
| `models` | OpenRouter-style fallback model list. |
| `stream_options.include_usage` | Common streaming usage expectation. |
| `parallel_tool_calls` | Useful for OpenAI/OpenRouter tool callers, but should be conditional by API adapter. |
| `metadata`, `user`, `session_id` | Common app/accounting/session fields. |

Adoption threshold:

```txt
Can a normal OpenAI/OpenRouter chat, tool-call, or JSON-output application change its base URL and API key and keep working?
```

If yes, the public MVP is credible. If the service only exposes Pi-native requests or rejects common OpenAI fields without clear compatibility docs, public adoption will be much harder.

## Residual Design Decisions

These are follow-up decisions from the current planning discussion.

### Mupt `pi-ai` Packaging

Routing now uses the published `@mupt-ai/pi-ai@0.78.0-mupt.1` base package so the routing service can deploy independently from agent-host.

Preferred sequence:

1. Commit the upstream `packages/ai` sync.
2. Add the router-relevant `pi-ai` feature work.
3. Use one focused commit per feature.
4. Test each feature against the providers it claims to support.
5. Publish a follow-up `@mupt-ai/pi-ai` version after those feature additions are working.

Existing `@mupt-ai/pi-agent-core` and `@mupt-ai/pi-coding-agent` can continue using their current upstream `@earendil-works/pi-ai` dependency until they need the forked `pi-ai` behavior.

### Endpoint Timing

The likely public endpoints remain:

```txt
POST /api/v1/chat/completions
GET /api/v1/models
```

Endpoint priority:

- Do not ship `GET /api/v1/credits` in the BYOK MVP. It is a billing/credit surface, and exposing it before Dari-side billing exists would add noise without improving visibility.
- Add `GET /api/v1/generation?id=...` after request/provider-call/usage persistence exists. That endpoint is useful for visibility and debugging, but it needs stored generation records to be meaningful.
- Store generation metadata for MVP visibility: selected model/provider, BYOK marker, status/error, latency, token usage, request id, provider call ids, and upstream ids where available.
- Do not store prompt/completion content by default. If customers need full request/response body logging, add it as an explicit opt-in setting and expose it separately through `GET /api/v1/generation/content?id=...`.
- Defer `GET /api/v1/providers`, `GET /api/v1/models/count`, and `GET /api/v1/models/{author}/{slug}/endpoints` until provider routing, richer model metadata, and provider endpoint policy are implemented.

Pi-native endpoints remain useful, especially for Dari agents, but the exact public/internal boundary can be decided when endpoint implementation starts.

When that stage starts, revisit:

- whether Pi-native ingress is public or internal-only
- whether the first public API ships `/api/v1/chat/completions` only or keeps `/v1/chat/completions` as a compatibility alias
- whether Anthropic-native `/messages` or OpenAI Responses `/responses` are deferred

### Model Slugs

Keep public model names close to Pi model identity instead of forcing exact OpenRouter slug compatibility.

The general rule is: public model strings should resolve cleanly to Pi's explicit `(provider, id)` model shape.

Examples:

```txt
anthropic/claude-sonnet-4.5                 -> provider=anthropic, id=claude-sonnet-4.5
openrouter/anthropic/claude-sonnet-4.5      -> provider=openrouter, id=anthropic/claude-sonnet-4.5
openai/gpt-5-mini                           -> provider=openai, id=gpt-5-mini
```

The router should not use an empty provider internally. If a caller wants OpenRouter, the provider should be explicit in the public slug or inferred by a Dari virtual route.

OpenRouter raw slugs such as `anthropic/claude-sonnet-4.5` can be supported later as a compatibility alias, but they should not drive the primary model namespace.

The `GET /api/v1/models` response should expose the model IDs the router accepts. Use OpenRouter's `/api/v1/models` response as a loose reference, especially:

- `id`
- `name`
- `context_length`
- `supported_parameters`
- modality/capability metadata
- pricing/cost metadata if/when relevant

Do not copy OpenRouter's exact response shape unless it helps SDK compatibility. The important goal is that users can discover valid Pi-style model slugs and know which request options are supported.

Dari virtual slugs can be decided later. Examples only:

```txt
dari/fast
dari/coding-small
dari/balanced
```

### BYOK Shape

OpenRouter's BYOK model is stored provider credentials scoped to a workspace/account. The user still sends an OpenRouter API key; OpenRouter resolves stored provider keys behind the scenes.

In OpenRouter BYOK mode, users can pay in two places:

- the upstream provider can bill usage against the user's provider key/account
- OpenRouter can charge its BYOK platform fee from the user's OpenRouter credits after the free BYOK request allowance

If the request is not using BYOK, the user pays OpenRouter credits for the model request instead of paying the upstream provider directly.

Dari MVP can choose a simpler shape:

- require a Dari router API key for auth, abuse prevention, rate limiting, and request attribution
- accept upstream provider keys per request or via a credential reference
- redact provider keys aggressively from logs/traces

Per-request provider keys are simpler for programmatic invocations and avoid storing provider secrets initially, but they are not identical to OpenRouter's stored BYOK control plane.

Current MVP contract:

```http
Authorization: Bearer <dari_router_api_key>
X-Dari-Provider-Api-Key: <upstream_provider_key>
```

`Authorization` authenticates the caller to Dari. `X-Dari-Provider-Api-Key` is the generic BYOK key passed to the selected provider through pi-ai `apiKey`. The provider key is per-request, is not stored, and should be redacted from logs/traces.

This generic provider-key shape assumes each request resolves to one concrete execution provider before calling pi-ai. It avoids a growing set of provider-specific headers such as `X-Dari-OpenAI-Api-Key`, `X-Dari-Anthropic-Api-Key`, or `X-Dari-Google-Api-Key` in the MVP.

For the initial `dari/routing` path, the routing-model selector itself uses a Dari-owned/service-owned credential. The selected execution model still uses the caller's generic BYOK provider key. Early routing should therefore either restrict candidates to the provider represented by `X-Dari-Provider-Api-Key`, or route only among candidates that can use the same supplied upstream credential.

Cross-provider BYOK routing is a later API design point. If one router request can choose between OpenAI, Anthropic, OpenRouter, Google, etc., the API will need stored provider credentials, credential references, or optional provider-specific headers so the selected provider has the correct upstream key.

For the first service, the Dari API key can be authorization, tracking, and coarse limit enforcement. It does not need to imply customer billing on day one.

MVP billing decision:

- do not charge users an additional Dari provider-service fee initially
- require a Dari API key for auth, tracking, logging, and coarse abuse control
- use BYOK/provider credentials for upstream provider billing
- revisit a Dari routing/service fee only if the product gains traction

### Database Shape

Use the existing agent-host Postgres setup for MVP, but keep routing data in separate tables.

Example routing-owned tables:

```txt
routing_api_keys
routing_requests
routing_provider_calls
routing_usage_rollups
```

This keeps future agent-host integration straightforward while avoiding a separate Cloud SQL instance or separate login system. If the existing migration setup makes a separate schema awkward, table prefixes are enough for the first version.

Do not store plaintext router API keys. Store hashes plus prefixes and show the full key only once when created.

### Routing Map

A routing map is config that maps a public model name to candidate Pi models and routing policy.

Example:

```txt
dari/coding-small:
  candidates:
    - provider: openrouter
      model: deepseek/deepseek-v4-pro
    - provider: openai
      model: gpt-5-mini
  fallback: before_first_token_only
  max_cost_per_1m_tokens: ...
```

This can start as static config. Later it can incorporate evals, task classification, historical success/failure, and agent workflow stage.

Fallback model lists are not required for the initial MVP. If a user requests a concrete model, the default behavior should be to try that model and fail clearly if it fails. Fallback should be added later for:

- explicit `models` fallback lists
- Dari virtual model slugs
- configured routing policies
- retryable provider failures before any streamed output has reached the client

### Structured Output

`response_format` means the caller asks for a constrained final assistant output.

Initial supported forms should be:

```txt
{ "type": "json_object" }
{ "type": "json_schema", "json_schema": { ... } }
```

The router should not treat this as raw pass-through. It affects route eligibility and correctness:

- if selected provider/model can enforce the requested format, map it
- if it cannot, reroute or reject
- do not silently accept strict schema requests that may produce unconstrained text

Provider-specific constrained decoding forms such as grammar/python remain excluded initially.

### Tool Streaming Adapter

Pi supports tools. The router work is compatibility translation:

```txt
OpenAI/OpenRouter request tools -> Pi Tool definitions
Pi toolcall_* events            -> OpenAI/OpenRouter streaming tool_call deltas
Pi final tool-call blocks       -> OpenAI/OpenRouter non-streaming assistant.tool_calls
```

This needs fixtures for:

- one tool call
- multiple tool calls
- streamed tool arguments
- tool-call ID preservation
- invalid/partial provider JSON recovery
- final `[DONE]` and usage chunk behavior

### Parallel Tool Calls

`parallel_tool_calls` is primarily a tool-call latency/throughput option: the model may emit multiple tool calls in one assistant turn instead of forcing a serial choose-tool, run-tool, continue loop.

It can also change behavior because the model may decide to call several tools before seeing any individual tool result. That is why it should be treated as semantically meaningful, not just a speed flag.

Policy:

```txt
absent -> use provider default
true   -> allow only for adapters with known-safe support
false  -> map only where the provider has a real disable control
```

If `parallel_tool_calls: true` is requested for an unsupported adapter, the router can consider accepting it only when `provider.require_parameters` is false and the response includes documented degradation metadata. For strict mode, reject.

Reference checked:

```txt
https://github.com/code-yeongyu/pi-openai-api-parallel-tool-calls
```

That repo is a Pi coding-agent extension. It intercepts `before_provider_request`, preserves explicit `parallel_tool_calls`, and adds `parallel_tool_calls: true` only for OpenAI-family payloads with tools. It is useful as a request-policy reference for `openai-completions` and OpenRouter chat completions, but it does not prove provider streaming safety or solve OpenAI Responses parser concerns.

### Usage Accounting

For BYOK, usage accounting still matters even if Dari is not paying the upstream provider bill.

Example provider call record:

```json
{
  "requestId": "req_123",
  "providerCallId": "pcall_456",
  "customerId": "cust_789",
  "byok": true,
  "provider": "openrouter",
  "model": "anthropic/claude-sonnet-4.5",
  "promptTokens": 12000,
  "completionTokens": 900,
  "cacheReadTokens": 8000,
  "cacheWriteTokens": 2000,
  "estimatedProviderCostUsd": null,
  "routerFeeUsd": null,
  "stopReason": "stop"
}
```

For service-owned keys, the same record can include estimated provider cost and customer credit/billing impact.

### Streaming Fallback

Fallback is easy before any output reaches the client and hard after streaming starts.

Safe cases:

- provider fails before HTTP stream starts
- provider fails before first model token/tool delta
- provider returns a retryable setup/auth/routing error

Risky case:

- provider has already streamed partial assistant output

Once the client has seen partial text or tool-call deltas, switching providers can produce duplicated text, inconsistent tool IDs, or a malformed assistant turn. Initial router fallback should therefore be `before_first_token_only` for streaming requests.

### Public Readiness Work

Current provider-error policy:

- expose upstream provider error metadata when the execution layer can recover it in a structured provider-facing shape
- do not expose implementation/runtime details such as the pi-ai runner name, Node stack traces, local file paths, package names, or subprocess stderr
- store generation/provider-call failure rows with the public-safe error message and code
- keep richer raw diagnostics out of the dashboard by default unless a later explicit debug mode is added

Before public release, decide and document:

- coarse rate limiting and abuse controls
- request ID and provider call ID propagation
- `X-Generation-Id` response header and later `/api/v1/generation?id=...` lookup behavior
- model metadata returned by `GET /api/v1/models`
- accepted/rejected/ignored field policy table
- usage chunk behavior for streaming
- provider key redaction policy
- whether OpenRouter-compatible provider routing fields are MVP or later

Do not over-invest in fine-grained rate limits for the first MVP. The initial service should have enough auth, logging, and coarse limits to prevent obvious abuse while moving quickly.

Planned public service/docs surface:

```txt
routing.dari.dev
```

Create a separate Mintlify docs service for the routing product later, modeled after the existing `dari-docs` setup used for `docs.dari.dev`.

### Deployment Target

Prefer Google Cloud for the first deployed service over Render.

Reasons:

- agent-host already has Google Cloud, Terraform, Secret Manager, Cloud Run, and GitHub Actions patterns
- provider keys and router API keys need managed secrets and auditability
- usage records and future router tables can live next to the existing backend infrastructure
- custom domain setup for `routing.dari.dev` should be easier to keep in the same infra/account

Render may be faster for a demo, but it creates another deployment/control-plane path to maintain. Use GCP unless there is an immediate deadline that makes Render materially faster.

Initial infra scope should stay small:

- one new service
- one router API key/auth path
- Supabase-backed dashboard login using the existing auth project
- no agent-host `/v1/me/bootstrap` call for routing-only users
- minimal request/provider-call usage table
- Secret Manager wiring for service-owned test keys if needed
- GitHub Actions deploy path based on existing agent-host patterns
