# OpenRouter API Options Reference

This is a compatibility reference for building a Dari routing API that can be swapped in for OpenRouter with minimal customer code changes.

It is not an implementation plan. It enumerates the public surface we should decide to support, reject, emulate, or pass through.

Sources checked on 2026-06-02:

- OpenRouter API overview: https://openrouter.ai/docs/api/reference/overview
- OpenRouter parameters: https://openrouter.ai/docs/api/reference/parameters
- OpenRouter chat completion reference: https://openrouter.ai/docs/api/api-reference/chat/send-chat-completion-request
- OpenRouter streaming: https://openrouter.ai/docs/api/reference/streaming
- OpenRouter provider routing: https://openrouter.ai/docs/guides/routing/provider-selection
- OpenRouter prompt caching: https://openrouter.ai/docs/guides/best-practices/prompt-caching
- OpenRouter plugins: https://openrouter.ai/docs/guides/features/plugins
- OpenRouter server tools: https://openrouter.ai/docs/guides/features/server-tools/overview
- OpenRouter errors/debugging: https://openrouter.ai/docs/api/reference/errors-and-debugging
- OpenRouter OpenAPI JSON/YAML: https://openrouter.ai/openapi.json and https://openrouter.ai/openapi.yaml

## Compatibility Goal

For OpenRouter-style customers, the primary endpoint to clone is:

```text
POST /api/v1/chat/completions
```

The first serious compatibility target should also include:

```text
GET /api/v1/models
GET /api/v1/models/count
GET /api/v1/providers
GET /api/v1/generation?id=...
GET /api/v1/credits
```

Those endpoints let clients discover models, inspect provider availability, correlate usage, and keep existing dashboards/client libraries working.

## Headers

| Header | Required | Meaning | Router note |
| --- | --- | --- | --- |
| `Authorization: Bearer <key>` | Yes | OpenRouter API key. | For our router, this is the customer auth key. Since the target is BYOK, provider keys may be stored separately or supplied through a secure key-management flow. |
| `Content-Type: application/json` | Yes for JSON bodies | Standard request body encoding. | Required for chat/responses/messages requests. |
| `HTTP-Referer` | No | App attribution URL for OpenRouter rankings. | Accept for compatibility. We can log it as app attribution metadata. |
| `X-OpenRouter-Title` | No | App display name. `X-Title` is also accepted by OpenRouter. | Accept both for compatibility. |
| `X-OpenRouter-Categories` | No | App marketplace categories. | Optional compatibility metadata. |
| `x-session-id` | No | Session grouping/sticky-routing key. Body `session_id` takes precedence. | Useful for prompt-cache-aware routing and usage grouping. |
| `X-OpenRouter-Experimental-Metadata` | No | `enabled` asks OpenRouter to include `openrouter_metadata` on responses. Default is `disabled`. | We can expose similar route/debug metadata, but should mark it experimental if shape may change. |
| Provider beta headers, e.g. `x-anthropic-beta` | No | Enables provider-specific beta behavior through OpenRouter. | Compatibility risk. Either pass through only to matching providers or reject with a clear unsupported-parameter error. |

## Endpoint Inventory

OpenRouter's OpenAPI spec currently exposes more than chat completion. For router parity, group them like this:

| Area | Endpoints | Compatibility priority |
| --- | --- | --- |
| Chat inference | `POST /chat/completions`, `POST /presets/{slug}/chat/completions` | Highest. This is the main OpenRouter swap endpoint. |
| OpenAI Responses-style inference | `POST /responses`, `POST /presets/{slug}/responses` | Later, unless customer traffic already uses Responses. |
| Anthropic Messages-style inference | `POST /messages`, `POST /presets/{slug}/messages` | Later. Useful for Anthropic-native clients. |
| Model discovery | `GET /models`, `GET /models/count`, `GET /models/user`, `GET /models/{author}/{slug}/endpoints`, `GET /providers`, `GET /endpoints/zdr` | High. Needed for clients that list models or check providers. |
| Usage and billing | `GET /generation`, `GET /generation/content`, `GET /activity`, `GET /credits` | Medium/high. Needed for cost tracking and debugging. |
| Customer keys and BYOK | `GET/POST /keys`, `GET /key`, `/auth/keys`, `/byok` | Medium. Our auth/BYOK model may differ, but public router customers will expect equivalent workflows. |
| Guardrails and observability | `/guardrails`, `/observability/destinations`, `/workspaces`, `/organization/members` | Later. Enterprise control-plane surface. |
| Other model modalities | `/embeddings`, `/rerank`, `/audio/speech`, `/audio/transcriptions`, `/videos` | Later unless required by customers. |

OpenAPI paths above omit the `/api/v1` prefix in the spec object. Public docs show the deployed base as `https://openrouter.ai/api/v1/...`.

## Chat Completion Request Shape

The exact OpenAPI `ChatRequest` requires only `messages`. Everything else is optional.

Doc/schema mismatches to track:

| Field/behavior | Where it appears | Note |
| --- | --- | --- |
| `prompt` | Older overview TypeScript response/request prose | Current OpenAPI `ChatRequest` does not include it. Treat as legacy compatibility only. |
| `top_k`, `min_p`, `top_a`, `repetition_penalty` | Parameter docs/model defaults | Not present in current OpenAPI `ChatRequest`, but users may send them. |
| `structured_outputs`, `include_reasoning`, `reasoning_effort`, `web_search_options`, `verbosity` | Parameter docs | Not all are current ChatRequest fields. Some are Responses-style or provider-native controls. |
| Provider-specific extras | Parameter docs | OpenRouter may forward extras like `safe_prompt` or `raw_mode` if the provider supports them. |

### Model Selection

| Field | Type | Meaning | Router note |
| --- | --- | --- | --- |
| `model` | string | Single requested model slug, e.g. `openai/gpt-5.2`. | Map to our model catalog or virtual routing aliases. |
| `models` | string[] | Ordered model candidates for fallback/routing. | Need policy: first compatible model, cheapest, explicit order, or internal route. |
| `route` | any, deprecated | Legacy routing field. | Accept only for compatibility or reject as deprecated. |

### Messages

`messages` is a list of chat messages.

| Role | Required fields | Optional fields | Notes |
| --- | --- | --- | --- |
| `system` | `role`, `content` | `name` | Content can be string or text parts. |
| `developer` | `role`, `content` | `name` | Same shape as system. |
| `user` | `role`, `content` | `name` | Content can be string or multimodal parts. |
| `assistant` | `role` | `content`, `name`, `tool_calls`, `reasoning`, `reasoning_details`, `refusal`, `audio`, `images` | Used for previous assistant turns and non-streaming response messages. |
| `tool` | `role`, `content`, `tool_call_id` | none in current schema | Tool-result message tied to a prior assistant tool call. |

Assistant prefill is supported by ending the `messages` array with an assistant message containing partial content. The provider should continue that partial assistant response. Our router should either preserve that exact final assistant message or reject prefill explicitly if a selected provider/Pi path cannot honor it.

Content part variants:

| Part | Shape | Meaning |
| --- | --- | --- |
| Text | `{ "type": "text", "text": "...", "cache_control"?: ... }` | Text block. Can carry per-block cache control. |
| Image | `{ "type": "image_url", "image_url": { "url": "...", "detail"?: "auto" \| "low" \| "high" } }` | Vision input. URL may be ordinary URL or data URL. |
| Audio | `{ "type": "input_audio", "input_audio": { "data": "...", "format": "wav" } }` | Base64 audio input. Supported formats vary by provider. |
| Video | `{ "type": "video_url", "video_url": { ... } }` | Video URL input. Provider/model dependent. |
| Legacy video | `{ "type": "input_video", ... }` | Legacy video input shape. |
| File | `{ "type": "file", "file": { "file_data"?: "...", "file_id"?: "...", "filename"?: "..." } }` | File/document input. Often requires file parser or provider support. |

### Sampling and Generation Parameters

The prose parameter docs say OpenRouter accepts these parameters and may also pass provider-specific extras through.

| Field | Type/range | Default in docs | Meaning | Router note |
| --- | --- | --- | --- | --- |
| `temperature` | float `0.0` to `2.0` | `1.0` | Controls randomness. | Pi supports temperature in simple options. |
| `top_p` | float `0.0` to `1.0` | `1.0` | Nucleus sampling. | Should expose for OpenRouter parity. |
| `top_k` | integer `>= 0` | `0` | Limit sampling to top K tokens. | Listed in prose docs and Responses schema, not current ChatRequest schema. Treat as compatibility pass-through if selected provider supports it. |
| `min_p` | float `0.0` to `1.0` | `0.0` | Minimum probability relative to best token. | Prose docs only for chat. Provider-specific support. |
| `top_a` | float `0.0` to `1.0` | `0.0` | Dynamic probability threshold based on max token probability. | Prose docs only for chat. Provider-specific support. |
| `frequency_penalty` | float `-2.0` to `2.0` | `0.0` | Penalizes repeated tokens by frequency. | OpenAI-compatible field. |
| `presence_penalty` | float `-2.0` to `2.0` | `0.0` | Penalizes tokens that already appeared. | OpenAI-compatible field. |
| `repetition_penalty` | float `0.0` to `2.0` | `1.0` | Provider-style repetition control. | Prose docs/model defaults, not ChatRequest schema. |
| `seed` | integer | none | Best-effort deterministic sampling. | Determinism is provider/model dependent. |
| `max_tokens` | integer `>= 1` | none | Deprecated max generated tokens. | OpenRouter says use `max_completion_tokens`; still needed for OpenAI-client compatibility. |
| `max_completion_tokens` | integer | none | Max completion tokens. | Preferred token limit for chat. |
| `stop` | string or string[] up to 4 | none | Stop sequences. | Must translate to Pi/provider stop behavior. |
| `logit_bias` | map token id string to number | none | Bias or ban specific tokens. | Strong compatibility field; likely provider-specific pass-through. |
| `logprobs` | boolean | false | Return token log probabilities. | Pi does not currently normalize token logprobs. Decide pass-through-only or unsupported. |
| `top_logprobs` | integer `0` to `20` | none | Number of likely token alternatives to return. Requires `logprobs`. | Same logprobs caveat. |
| `verbosity` | enum `low`, `medium`, `high`, `xhigh`, `max` | docs say medium | Controls response detail for providers/models that support it. | Prose docs; OpenAI Responses-style field, Anthropic maps differently. |

OpenRouter's overview also states that if the chosen model does not support a parameter, OpenRouter may ignore that parameter and forward the rest to the underlying model API. That is an important compatibility behavior, but it can hide bugs for strict use cases. For our router, prefer explicit `require_parameters` handling over silent ignore when a parameter changes output guarantees.

### Structured Output and Response Format

| Field | Shape | Meaning | Router note |
| --- | --- | --- | --- |
| `response_format` | `{ "type": "text" }` | Default text. | Exact schema includes this variant. |
| `response_format` | `{ "type": "json_object" }` | JSON mode; model should emit valid JSON. | Should be supported for swap compatibility. Also instruct model in messages. |
| `response_format` | `{ "type": "json_schema", "json_schema": { "name": "...", "strict"?: true, "schema": {...} } }` | Structured output against JSON Schema. | Hard compatibility field. Route only to providers/models that support it or fail clearly. |
| `response_format` | `{ "type": "grammar", "grammar": "..." }` | Grammar-constrained output. | Provider-specific. Likely later/pass-through. |
| `response_format` | `{ "type": "python" }` | Python-code response format. | Provider-specific. Likely later/pass-through. |
| `structured_outputs` | boolean | Prose-doc flag indicating model can use `response_format.type = json_schema`. | Listed as a parameter and model capability. Not a current ChatRequest schema field. |

Important: OpenRouter recommends `provider.require_parameters: true` when the caller requires structured outputs. Otherwise OpenRouter may route to a provider that ignores unsupported parameters.

### Reasoning Fields

| Field | Shape | Meaning | Router note |
| --- | --- | --- | --- |
| `reasoning` | `{ "effort"?: "xhigh" \| "high" \| "medium" \| "low" \| "minimal" \| "none", "summary"?: ... }` | ChatRequest reasoning configuration. | Maps to provider-specific reasoning/thinking controls. Pi already has reasoning-aware normalization. |
| `reasoning.enabled` | boolean | Reasoning mode enablement in broader OpenAPI reasoning config. | Present in shared schema, not the inline ChatRequest schema shown for chat. |
| `reasoning.max_tokens` | integer | Max reasoning tokens in broader OpenAPI reasoning config. | Present in shared schema. |
| `include_reasoning` | boolean | Deprecated alias for excluding/including reasoning output. | Prose docs only. Accept for compatibility if customers use it. |
| `reasoning_effort` | enum `xhigh`, `high`, `medium`, `low`, `minimal`, `none` | OpenAI-style reasoning effort. | Prose docs. Could map into `reasoning.effort`. |

### Tools

OpenRouter has three related concepts:

- User-defined tools: caller defines a function, model emits a tool call, caller executes it.
- Server tools: caller includes an `openrouter:*` tool, model can call it, OpenRouter executes it.
- Plugins: always run once when enabled and mutate request/response.

User-defined function tool:

```json
{
  "type": "function",
  "function": {
    "name": "get_weather",
    "description": "Get weather",
    "parameters": { "type": "object", "properties": {} },
    "strict": false
  },
  "cache_control": { "type": "ephemeral" }
}
```

| Field | Type | Meaning | Router note |
| --- | --- | --- | --- |
| `tools` | array | Function tools and OpenRouter server tools. | Pi supports user tools; OpenRouter server tools require our service to implement or reject. |
| `tool_choice` | `"none"`, `"auto"`, `"required"`, named function object, or server-tool choice | Controls tool use. | Need exact mapping into Pi/tool-call behavior. |
| `parallel_tool_calls` | boolean, default true | Allows multiple tool calls in one assistant turn. | Must preserve if selected provider supports it. |
| `stop_server_tools_when` | array of stop conditions | Stops OpenRouter server-tool agent loop. | Only relevant if we implement server tools. |

Server tools currently in OpenAPI/docs:

| Tool type | Meaning | Key options |
| --- | --- | --- |
| `openrouter:web_search` | Search web for current info. | `max_results`, domain filters, engine/user location in related config. |
| `openrouter:web_fetch` | Fetch URL/PDF content and return text to model. | `engine`, `max_uses`, `max_content_tokens`, `allowed_domains`, `blocked_domains`. |
| `openrouter:datetime` | Return current date/time. | `timezone`. |
| `openrouter:image_generation` | Generate images from prompt during request. | image model, size, quality/provider-specific options. |
| `openrouter:chat_search_models` | Search available models. | OpenAPI includes this server tool. |

`stop_server_tools_when` conditions:

| Condition | Shape | Meaning |
| --- | --- | --- |
| Step count | `{ "type": "step_count_is", "step_count": 5 }` | Stop after N server-tool loop steps. |
| Tool called | `{ "type": "has_tool_call", "tool_name": "finalize" }` | Stop after named tool is called. |
| Max tokens | `{ "type": "max_tokens_used", "max_tokens": 10000 }` | Stop after cumulative token use. |
| Max cost | `{ "type": "max_cost", "max_cost_in_dollars": 0.5 }` | Stop after cumulative loop cost. |
| Finish reason | `{ "type": "finish_reason_is", "reason": "length" }` | Stop after provider emits a finish reason. |

### Provider Routing Options

`provider` is OpenRouter's request-level routing preference object.

| Field | Type | Meaning | Router note |
| --- | --- | --- | --- |
| `order` | string[] | Try providers in explicit order. | If set, this should override automatic routing. |
| `only` | string[] | Only allow these provider slugs. | Hard filter. |
| `ignore` | string[] | Exclude these provider slugs. | Hard negative filter. |
| `allow_fallbacks` | boolean | If false, do not fall back when selected/custom provider fails. | Important for predictable billing/debugging. |
| `require_parameters` | boolean | Only route to providers that support all requested params. | Critical for structured output/tools/logprobs correctness. |
| `data_collection` | `"allow"` or `"deny"` | Allow or deny providers that store/train on data. | Enterprise-sensitive hard filter. |
| `zdr` | boolean | Restrict to zero-data-retention endpoints. | Enterprise-sensitive hard filter. |
| `quantizations` | string[] | Filter by quantization, e.g. `fp8`. | Model/provider availability filter. |
| `max_price` | object | Max price by `prompt`, `completion`, `image`, `audio`, `request`. | Useful for price-aware routing. Units are OpenRouter price conventions. |
| `sort` | `"price"`, `"throughput"`, `"latency"`, `"exacto"` or sort config | Sort available providers if `order` absent. | Defines route priority; should disable load balancing if matching OpenRouter semantics. |
| `preferred_max_latency` | number/config | Prefer providers below latency target. | Soft/hard semantics need checking before implementation. |
| `preferred_min_throughput` | number/config | Prefer providers above throughput target. | Soft/hard semantics need checking before implementation. |
| `enforce_distillable_text` | boolean | Only models where distillation is allowed. | Likely not needed initially unless eval/distillation customers ask. |

OpenRouter's default behavior may ignore unsupported parameters unless `require_parameters` is true. Our router should be stricter by default during early rollout or clearly document fallback behavior.

### Plugins

Plugins are configured with a `plugins` array. They run once when enabled, unlike server tools.

| Plugin `id` | Main purpose | Options from OpenAPI |
| --- | --- | --- |
| `web` | Deprecated web-search plugin. Docs now prefer `openrouter:web_search` server tool. | `enabled`, `engine`, `include_domains`, `exclude_domains`, `max_results`, `max_uses`, `search_prompt`, `user_location`. |
| `web-fetch` | Fetch URL content. | `allowed_domains`, `blocked_domains`, `max_content_tokens`, `max_uses`. |
| `file-parser` | Parse PDF/file inputs. | `enabled`, `pdf.engine`. |
| `response-healing` | Repair malformed JSON responses. | `enabled`. |
| `context-compression` | Compress overlong context with middle-out/message transforms. | `enabled`, `engine`. |
| `auto-router` | OpenRouter model selector. | `enabled`, `allowed_models`, `cost_quality_tradeoff` from 0 to 10. |
| `pareto-router` | Coding-quality tier for Pareto code router. | `enabled`, `min_coding_score` from 0 to 1. |
| `fusion` | Multi-model panel/judge synthesis. | `enabled`, `analysis_models` up to 8, `model`, `max_tool_calls` 1 to 16. |
| `moderation` | Moderation plugin. | `id` only in current OpenAPI. |

OpenRouter also has account/workspace default plugin settings. Request-level settings take precedence unless an admin prevents overrides. For our router, this maps to customer/org policy defaults.

### Cache, Session, Trace, and Debug

| Field | Type | Meaning | Router note |
| --- | --- | --- | --- |
| `cache_control` | `{ "type": "ephemeral", "ttl"?: "1h" }` | Top-level automatic prompt caching, currently described for Anthropic Claude models. | OpenRouter uses sticky routing to improve cache hits. For our router, record cache read/write tokens and consider session stickiness later. |
| Per-text-part `cache_control` | same cache-control object | Explicit cache breakpoint on a content block. | Pi has cache-related concepts; map carefully by provider. |
| `session_id` | string, max 256 | Conversation/workflow grouping and sticky-routing key. Body beats `x-session-id`. | Useful for agent sessions, usage grouping, and cache stickiness. |
| `metadata` | string map | Up to 16 pairs, 64-char keys, 512-char values in ChatRequest docs. | Client-defined metadata for logging/billing. |
| `user` | string | End-user identifier for abuse/accounting. | Should be stored for customer-visible usage, not sent blindly to all providers unless intended. |
| `trace` | object | Observability metadata; known keys include `trace_id`, `trace_name`, `span_name`, `generation_name`, `parent_span_id`. | Good fit for our request/provider-call IDs. |
| `debug.echo_upstream_body` | boolean | Streaming-only debug chunk containing transformed upstream body. | Dangerous for secrets/sensitive prompts. Gate behind explicit debug authorization if implemented. |

OpenRouter usage responses include cache metrics under `usage.prompt_tokens_details.cached_tokens` and `usage.prompt_tokens_details.cache_write_tokens`.

### Streaming

Set:

```json
{ "stream": true }
```

OpenRouter streams Server-Sent Events. Chunks use OpenAI-compatible `chat.completion.chunk` JSON, and docs note that OpenRouter may also send SSE comments such as:

```text
: OPENROUTER PROCESSING
```

Those comments are not JSON and clients should ignore them.

OpenRouter also returns a generation ID in `X-Generation-Id` for chat completions, completions, responses, and messages. That is useful for correlating streamed and non-streamed generations with later `/generation?id=...` lookups.

`stream_options` currently has `include_usage`, but OpenRouter's OpenAPI marks it deprecated/no-op because full usage is included.

Live comparison against OpenRouter on 2026-06-03:

- OpenRouter returned `Content-Type: text/event-stream`, `X-Generation-Id`, optional keepalive comments, `chat.completion.chunk` objects, provider metadata fields such as `provider` and `system_fingerprint`, and `[DONE]`.
- OpenRouter attached usage to a final completion chunk that still included a `choices` entry with `finish_reason: "stop"`.
- The current Dari router returns `text/event-stream; charset=utf-8`, `chat.completion.chunk` objects, `[DONE]`, and a final usage chunk when `stream_options.include_usage` is true.
- The current Dari router does not yet emit `X-Generation-Id`, OpenRouter-style provider metadata fields, or keepalive comments.
- The current Dari router follows the OpenAI `stream_options.include_usage` shape more closely by emitting usage in a separate chunk with `choices: []`. This is SDK-friendly but not byte-for-byte OpenRouter behavior.

### Other ChatRequest Fields

| Field | Type | Meaning | Router note |
| --- | --- | --- | --- |
| `modalities` | array of `text`, `image`, `audio` | Desired output modalities. | OpenRouter chat supports text/image/audio outputs by model. Pi-router MVP can probably start text-only. |
| `image_config` | provider-specific string/number/list/object values | Image output configuration such as aspect ratio or quality. | Needs model-specific validation. |
| `service_tier` | `auto`, `default`, `flex`, `priority`, `scale` | Upstream processing tier. | OpenAI-like tiering. For us, map to customer plan/provider priority or reject. |
| `web_search_options` | map | Native web search settings for providers that support it. | Prose docs. Separate from `openrouter:web_search` server tool. |

## Chat Completion Response Shape

Non-streaming response:

```json
{
  "id": "chatcmpl-123",
  "object": "chat.completion",
  "created": 1677652288,
  "model": "openai/gpt-4",
  "choices": [
    {
      "index": 0,
      "finish_reason": "stop",
      "message": {
        "role": "assistant",
        "content": "..."
      },
      "logprobs": null
    }
  ],
  "system_fingerprint": "fp_...",
  "usage": {
    "prompt_tokens": 10,
    "completion_tokens": 15,
    "total_tokens": 25
  }
}
```

Response fields to preserve:

| Field | Meaning |
| --- | --- |
| `id` | Completion/generation ID. |
| `object` | `chat.completion` for non-streaming. |
| `created` | Unix timestamp. |
| `model` | Model used. If router selected a fallback, decide whether this is requested model, resolved model, or both with metadata. |
| `choices[].message` | Assistant message with content, reasoning, refusal, tool calls, images/audio if applicable. |
| `choices[].finish_reason` | `tool_calls`, `stop`, `length`, `content_filter`, `error`, or null. |
| `choices[].logprobs` | Token-level logprobs when requested and supported. |
| `usage` | Token/cost usage. |
| `openrouter_metadata` | Optional router metadata when header opt-in is enabled. |
| `service_tier` | Upstream service tier actually used. |
| `system_fingerprint` | Provider/system fingerprint, nullable. |

Streaming chunk:

```json
{
  "id": "chatcmpl-123",
  "object": "chat.completion.chunk",
  "created": 1677652288,
  "model": "openai/gpt-4",
  "choices": [
    {
      "index": 0,
      "delta": {
        "role": "assistant",
        "content": "Hello"
      },
      "finish_reason": null
    }
  ]
}
```

Streaming delta fields include:

| Delta field | Meaning |
| --- | --- |
| `role` | Usually initial assistant role. |
| `content` | Text content delta. |
| `reasoning` | Reasoning delta. |
| `reasoning_details` | Structured reasoning detail delta. |
| `refusal` | Refusal delta. |
| `tool_calls` | Incremental function-call/tool-call deltas. |
| `audio` | Audio output delta/data. |

The final chunk can include `usage`. Stream errors can appear as a chunk with an `error` object.

## Usage and Cost Shape

`usage` should support:

| Field | Meaning |
| --- | --- |
| `prompt_tokens` | Input tokens. |
| `completion_tokens` | Output tokens. |
| `total_tokens` | Sum of prompt and completion tokens. |
| `cost` | OpenRouter-style total cost if available. |
| `is_byok` | Whether the provider call used a BYOK credential. |
| `cost_details.upstream_inference_prompt_cost` | Upstream prompt cost. |
| `cost_details.upstream_inference_completions_cost` | Upstream completion cost. |
| `cost_details.upstream_inference_cost` | Combined upstream cost when provider reports it that way. |
| `prompt_tokens_details.cached_tokens` | Cache-read prompt tokens. |
| `prompt_tokens_details.cache_write_tokens` | Cache-write prompt tokens. |
| `prompt_tokens_details.audio_tokens` | Audio input tokens. |
| `prompt_tokens_details.video_tokens` | Video input tokens. |
| `completion_tokens_details.reasoning_tokens` | Reasoning output tokens. |
| `completion_tokens_details.audio_tokens` | Audio output tokens. |
| `completion_tokens_details.image_tokens` | Image output tokens. |
| `completion_tokens_details.accepted_prediction_tokens` | Accepted prediction tokens. |
| `completion_tokens_details.rejected_prediction_tokens` | Rejected prediction tokens. |
| `server_tool_use.web_search_requests` | Server-side tool usage count for web search when present. |

For BYOK, we may not know actual provider-side billed cost unless the provider reports it or we estimate from model pricing. Keep `is_byok` explicit and separate estimated cost from billed cost.

## Router Metadata

When `X-OpenRouter-Experimental-Metadata: enabled` is set, OpenRouter may include `openrouter_metadata`.

Known fields from the OpenAPI schema include:

| Field | Meaning |
| --- | --- |
| `requested` | Requested model/route. |
| `strategy` | Routing strategy such as `direct`, `auto`, `free`, `latest`, `alias`, `fallback`, `pareto`, `bodybuilder`, `fusion`. |
| `region` | Serving region, nullable. |
| `summary` | Human-readable route summary. |
| `attempt` | Selected attempt number. |
| `attempts` | Provider attempts with provider/model/status. |
| `is_byok` | Whether selected provider call used BYOK. |
| `endpoints.total` | Total endpoints considered. |
| `endpoints.available` | Available endpoint list with selected marker. |
| `params` | Router params such as version group, quality floor, throughput floor. |
| `pipeline` | Guardrail/plugin/server-tool/compression/healing stages that actually ran. |

OpenRouter marks router metadata experimental. Our router should do the same until the shape is stable.

## Generation Storage

OpenRouter separates generation metadata from stored prompt/completion content:

- `GET /api/v1/generation?id=...` returns request and usage metadata.
- `GET /api/v1/generation/content?id=...` returns stored prompt and completion content when content logging is enabled.

OpenRouter privacy docs say prompt/completion content is not logged by default; metadata is stored by default for reporting and logs.

Mirror this for Dari:

- Store generation metadata by default for MVP visibility.
- Keep prompt/completion body storage off by default.
- Add content storage only as an explicit org/key/request opt-in, with a separate `GET /api/v1/generation/content?id=...` endpoint and clear retention/redaction policy.

## Models API Options

`GET /api/v1/models` query params:

| Query param | Meaning |
| --- | --- |
| `category` | Filter by use case: `programming`, `roleplay`, `marketing`, `marketing/seo`, `technology`, `science`, `translation`, `legal`, `finance`, `health`, `trivia`, `academia`. |
| `supported_parameters` | Comma-separated parameter filter, e.g. `temperature`, `response_format`. |
| `output_modalities` | Comma-separated `text`, `image`, `audio`, `embeddings`, or `all`. Defaults to `text`. |

`GET /api/v1/models/count` supports `output_modalities`.

`GET /api/v1/models/{author}/{slug}/endpoints` returns provider endpoint options for a model. This matters for provider routing, ZDR, price, throughput, latency, context length, supported parameters, and BYOK availability.

## Error and Debug Surface

Standard pre-generation errors are JSON:

```json
{
  "error": {
    "code": 400,
    "message": "Invalid request",
    "metadata": {}
  }
}
```

OpenRouter uses the HTTP status code for request/auth/credit errors before generation starts. Common codes include `400`, `401`, `402`, `403`, `408`, `429`, `502`, and `503`. On `429` and `503`, OpenRouter may include `Retry-After`.

Once streaming has started, mid-stream errors are SSE events with `object: "chat.completion.chunk"`, top-level `error`, and a choice whose `finish_reason` is `"error"`. The HTTP status remains `200` because headers were already sent.

`debug.echo_upstream_body` is streaming-only for Chat Completions. When true, OpenRouter sends an initial debug chunk with empty `choices` and a `debug.echo_upstream_body` field containing the transformed provider request body. Do not expose this in production without authorization/redaction because it can leak prompt data and provider payload details.

## Responses API Difference

OpenRouter also exposes:

```text
POST /api/v1/responses
```

This is OpenAI Responses-style, not Chat Completions-style. Its request body overlaps with chat but includes different fields:

| Responses field | Meaning |
| --- | --- |
| `input` | String or structured input items. |
| `instructions` | System/developer-style instructions. |
| `previous_response_id` | Continue from previous response. |
| `prompt` | Stored prompt template. |
| `prompt_cache_key` | OpenAI-style prompt cache key. |
| `max_output_tokens` | Responses-style output token cap. |
| `max_tool_calls` | Responses/server-tool loop cap. |
| `text` | Text output config, including format and verbosity. |
| `include` | Extra output fields such as file search results or image URLs. |
| `background` | Background response mode. |
| `store` | Store response. |
| `safety_identifier` | User safety identifier. |
| `truncation` | `auto` or `disabled`. |

Do not blindly map Chat Completions fields to Responses fields. `response_format` in Chat Completions is not the same field as `text.format` in Responses.

## Unsupported-or-Pass-Through Policy We Need

OpenRouter says callers may send documented parameters plus provider-specific extras; OpenRouter passes some provider-specific parameters through, such as Mistral `safe_prompt` or Hyperbolic `raw_mode`.

For our router, choose one policy per field:

| Policy | Use when |
| --- | --- |
| First-class normalized | Field affects routing, billing, logs, provider selection, or Pi-native execution. |
| Provider-family pass-through | Field only works for selected OpenAI/OpenRouter-compatible upstream and does not affect routing. |
| Accepted but ignored | Only for harmless compatibility fields where OpenRouter ignores them too. Should be rare. |
| Reject with clear error | Field is semantically important and unsupported, e.g. strict JSON schema on a provider we cannot enforce. |

Early recommendation:

- First-class: `model`, `models`, `messages`, `stream`, `temperature`, `top_p`, token limits, `stop`, `tools`, `tool_choice`, `parallel_tool_calls`, `response_format`, `reasoning`, `provider`, `session_id`, `metadata`, `user`, usage/cost fields.
- Pass-through later: `logit_bias`, `logprobs`, `top_logprobs`, `service_tier`, `image_config`, provider beta headers, provider-specific sampling parameters.
- Reject initially: OpenRouter server tools, plugins, multimodal output, grammar/python response formats, debug upstream body echo, Responses API fields, unless explicitly implemented.

## MVP Compatibility Checklist

For a public router that lets OpenRouter users switch endpoints, implement this first:

- `POST /api/v1/chat/completions`
- Bearer auth, JSON body, OpenRouter attribution headers accepted
- SSE streaming with OpenAI-compatible `chat.completion.chunk` events and `[DONE]`
- Non-streaming OpenAI-compatible `chat.completion` response
- Model catalog with Pi-style public slugs; OpenRouter-like aliases can be added later if useful for migration
- Defer model fallback with `models` unless a concrete customer needs it
- Defer most provider preferences; consider `require_parameters` first because it affects correctness for structured output and tools
- Common generation fields: `temperature`, `top_p`, `max_tokens`, `max_completion_tokens`, `stop`, `seed`
- Tool calling: user-defined function tools, `tool_choice`, `parallel_tool_calls`
- Structured output: `json_object` and `json_schema` where selected upstream supports it
- Reasoning options mapped to Pi/provider support where available
- Usage object with prompt/completion/total tokens and BYOK marker
- `X-Generation-Id`/request ID equivalent
- Clear unsupported-field errors for plugins/server tools/multimodal/logprobs until implemented

This leaves the service small enough to ship while preserving the right public API shape.
