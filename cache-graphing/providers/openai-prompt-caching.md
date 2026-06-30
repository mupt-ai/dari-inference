# OpenAI Prompt Caching

Last updated: 2026-06-23.

## Evidence Status

Primary behavior evidence comes from OpenAI's official prompt-caching guide, pricing page, API references, cookbook, and launch blog. Public SDK evidence is useful for schema and parameter literals, but it does not reveal backend serving internals. Sources: [OAI-PC], [OAI-PRICING], [OAI-RESP-CREATE], [OAI-CHAT-CREATE], [OAI-COOKBOOK], [OAI-BLOG], [OAI-SDK-PY-CHAT], [OAI-SDK-PY-RESP], [OAI-SDK-PY-USAGE].

## Mechanism

OpenAI prompt caching is automatic on supported API requests; there is no explicit cache-write call and no separate cache-write fee. OpenAI says Prompt Caching is enabled for all recent models, `gpt-4o` and newer. OpenAI describes routing requests to servers that recently processed the same prompt, making repeated prompt prefixes cheaper and faster. Source: [OAI-PC].

Hits require an exact prompt prefix match. Static content such as instructions, examples, tool definitions, schemas, and long shared context should be placed at the beginning; dynamic or user-specific content should be placed at the end. Images and tools must also remain identical when they are part of the prefix. Source: [OAI-PC].

Eligibility starts at 1024 input/prompt tokens. Requests under 1024 tokens still report a cached-token field, but it is zero. Sources: [OAI-PC], [OAI-BLOG].

When the prefix is eligible and has been seen recently, OpenAI caches the longest previously computed prefix. The original OpenAI launch blog documents that cached prefixes start at 1024 tokens and increase in 128-token increments. A 2006-token prompt with a repeated prefix can therefore report 1920 cached tokens, because `1024 + floor((2006 - 1024) / 128) * 128 = 1920`. Source: [OAI-BLOG].

The cacheable prefix can include messages, images, audio, tool definitions, and structured-output schemas. Structured-output schemas are treated as prefix material attached to the system/developer side of the request, so schema changes should be modeled as cache-breaking. Sources: [OAI-PC], [OAI-COOKBOOK].

## Routing Hints

`prompt_cache_key` is a routing hint, not a semantic cache key. OpenAI combines it with a prefix hash to improve backend cache locality, but exact-prefix matching is still required. Source: [OAI-PC].

The routing prefix hash typically uses the first 256 tokens, but OpenAI says the exact length varies by model. The calculator should not treat 256 as a billing or cache-size boundary. Source: [OAI-PC].

OpenAI documents backend overflow around a unique prefix plus `prompt_cache_key` combination when request volume is roughly above 15 requests per minute. Above that, similar requests may spread to additional machines and miss cache until those machines warm. Sources: [OAI-PC], [OAI-COOKBOOK].

The API reference exposes `prompt_cache_key` on Responses and Chat Completions create requests. OpenAI's guide recommends choosing a stable key from the shared prefix category rather than from a globally unique user identifier. Sources: [OAI-RESP-CREATE], [OAI-CHAT-CREATE], [OAI-PC].

## Retention

OpenAI documents two retention modes: in-memory and extended `24h`. The in-memory policy generally retains cached prefixes for 5 to 10 minutes of inactivity, up to a maximum of one hour, in volatile GPU memory. Sources: [OAI-PC], [OAI-BLOG].

Extended prompt caching keeps cached prefixes active for up to 24 hours. OpenAI explains that extended retention offloads key/value tensors to GPU-local storage when memory is full, and that only key/value tensors may be persisted in local storage while original customer content is retained only in memory. OpenAI's FAQ further says extended key/value tensors are retained for 1-2 hours in most usage and at most 24 hours. Sources: [OAI-PC], [OAI-COOKBOOK].

For `gpt-5.5`, `gpt-5.5-pro`, and future models, OpenAI says only `24h` is supported. For older models supporting both `in_memory` and `24h`, non-ZDR organizations default to `24h`, while ZDR organizations default to `in_memory` when `prompt_cache_retention` is unspecified. Source: [OAI-PC].

Extended prompt caching is not blocked for ZDR projects, but OpenAI says the key/value tensors are derived from customer content and may be stored temporarily in GPU-local storage until cache expiration. For Data Residency, OpenAI says in-memory caching does not impact Data Residency and extended caching is kept in-region only when using Regional Inference. Source: [OAI-PC].

Manual cache clearing is not documented as available. The calculator should rely on TTL/retention and actual usage telemetry, not on a user-triggered cache-clear flow. Source: [OAI-PC].

## Token Accounting

Responses API usage exposes total input tokens and cached input detail as `usage.input_tokens` and `usage.input_tokens_details.cached_tokens`. Cost accounting should treat cached tokens as a subset of input tokens, not as additive tokens. Source: [OAI-RESP-CREATE].

Chat Completions usage exposes total prompt tokens and cached prompt detail as `usage.prompt_tokens` and `usage.prompt_tokens_details.cached_tokens`. Cost accounting should treat cached tokens as a subset of prompt tokens. Source: [OAI-CHAT-CREATE].

The OpenAI Python SDK confirms the same split: Responses usage has `input_tokens_details.cached_tokens`, while completion usage has `prompt_tokens_details.cached_tokens`. Sources: [OAI-SDK-PY-USAGE], [OAI-SDK-PY-COMPLETION-USAGE].

The prompt-caching guide text still refers to `usage.prompt_tokens_details.cached_tokens` for both Response and Chat objects, while the Responses API reference uses `input_tokens_details.cached_tokens`. Treat the endpoint-specific API reference as authoritative for field names, and handle both defensively in telemetry ingestion. Sources: [OAI-PC], [OAI-RESP-CREATE], [OAI-CHAT-CREATE].

Calculator formula for OpenAI:

```text
responses_uncached_input = usage.input_tokens - usage.input_tokens_details.cached_tokens
responses_cached_input   = usage.input_tokens_details.cached_tokens

chat_uncached_input = usage.prompt_tokens - usage.prompt_tokens_details.cached_tokens
chat_cached_input   = usage.prompt_tokens_details.cached_tokens

cost =
  uncached_input_tokens * input_rate
+ cached_input_tokens   * cached_input_rate
+ output_tokens         * output_rate
+ separate tool fees, when applicable
```

Sources: [OAI-RESP-CREATE], [OAI-CHAT-CREATE], [OAI-PRICING].

## Pricing Buckets

The OpenAI pricing page has separate `Input`, `Cached input`, and `Output` buckets. Rates vary by model, context tier, and processing tier such as Standard, Batch, Flex, and Priority. Source: [OAI-PRICING].

Do not hardcode a universal "90 percent cheaper" rule. Current pricing tables show model-specific cached-input rates and some rows where cached-input pricing is absent. Source: [OAI-PRICING].

Regional/data-residency processing has a documented 10 percent uplift for eligible models released on or after 2026-03-05. If the router supports regional processing, the cost calculator needs a regional multiplier layer after token-bucket pricing. Source: [OAI-PRICING].

Flex processing is priced at Batch API rates and can receive additional discounts from prompt caching. If the router exposes `service_tier: "flex"`, model pricing lookup needs to account for that processing tier before or alongside cached-input pricing. Source: [OAI-FLEX].

OpenAI says cached prompts still contribute to TPM rate limits; caching reduces latency and cost, not rate-limit accounting. Source: [OAI-PC].

## Cache Breakers And Hit-Rate Risks

Any change before the repeated prefix boundary can break the hit: changed instructions, examples, system/developer content, tools, structured-output schema, images, image detail settings, reasoning effort, timestamps, whitespace, or truncation/compaction near the beginning of the prompt. Sources: [OAI-PC], [OAI-COOKBOOK].

Chat Completions does not preserve hidden reasoning state between turns. OpenAI's cookbook says Responses can achieve better cache utilization for reasoning workflows because Responses can carry state via `previous_response_id` or encrypted reasoning items. Source: [OAI-COOKBOOK].

`prompt_cache_key` does not guarantee stickiness. OpenAI explicitly frames routing as load-balanced and best-effort; the key increases the chance that similar prompts hit the same server. Source: [OAI-COOKBOOK].

Prompt caching does not cache or replay output. OpenAI says output generation is computed anew each time and the final response is not influenced by whether the prompt prefix was cached. Source: [OAI-PC].

## Realtime API

OpenAI's Realtime API also supports automatic prompt caching for multi-turn sessions. OpenAI says Realtime caching applies when Response input tokens match a previous Response, but it is best-effort and not guaranteed. Source: [OAI-REALTIME-COSTS].

Realtime truncation can reduce cache rate because dropping older conversation items changes the beginning of the next Response input. OpenAI recommends configuring truncation to drop more than the minimum when needed, creating headroom before another truncation event. Source: [OAI-REALTIME-COSTS].

## Public Repo Findings

DeepWiki inspection of `openai/openai-python`, `openai/openai-node`, and `openai/openai-cookbook` found generated SDK/API fields and the cookbook notebook, but not backend cache-key algorithms, eviction, or serving mechanics. Source: [DEEPWIKI-SDKS-2].

The current OpenAI Python SDK generated types use `prompt_cache_retention: "in_memory" | "24h"` for Chat Completions and Responses. Some rendered API reference pages have shown `in-memory`; OpenAI Python issue 2883 reports that the API accepted `in_memory`. Treat `in_memory` as the current SDK/guide spelling, and avoid normalizing it to `in-memory`. Sources: [OAI-SDK-PY-CHAT], [OAI-SDK-PY-RESP], [OAI-PY-ISSUE-2883].

## Open Questions

- Whether cache state can ever be reused across different OpenAI model IDs is not documented. Model switching should be treated as cold unless confirmed by telemetry. Source: [OAI-PC].
- The exact prefix-hash length used for routing is described as variable by model, so the calculator should not rely on it for deterministic prediction. Source: [OAI-PC].
- Cache hits are best-effort and affected by backend routing and load, so estimates should display confidence or expected-hit probability rather than a deterministic yes/no outside observed telemetry. Sources: [OAI-PC], [OAI-COOKBOOK].
