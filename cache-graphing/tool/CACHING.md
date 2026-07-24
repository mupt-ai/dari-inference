# Prompt Caching Logic

This document records the caching rules used by the cache cost curve calculator. It separates documented provider behavior from local benchmark observations and calculator assumptions.

The calculator models prompt-cache economics for chat-style requests. It does not try to model every retention or eviction path over wall-clock time. When a provider leaves hit behavior unspecified, the calculator uses an editable request-level hit probability.

## Shared Model

Prompt caching reuses provider-side prompt-reading work for repeated prefixes. Public provider docs describe this as reusing cached prompt or KV state from the prefill phase; responses are still generated again and output text is not cached. [O1] [O2] [F1]

Cache matching is prefix-based. Static content should come before variable content, because changing early content invalidates reuse for everything after it. [O2] [A1] [F1]

The calculator treats cache portability across providers and models as undocumented. Switching from OpenAI to Anthropic, Anthropic to Fireworks, or one model ID to another is modeled as cold at the switch point unless measured separately.

Hit probabilities are request-level probabilities. A `0.95` hit probability means roughly 95 out of 100 similar warm requests are expected to report a substantial cache read. It is not a token-weighted fraction. The calculator estimates cost as `P(hit) * cost(full hit) + P(miss) * cost(full miss)`, subject to each provider's documented partial-prefix behavior.

For future turns, the readable cached prefix deliberately lags the full request by one request. A provider can read only a prefix that appeared in an earlier request input. The assistant output from the immediately previous generation appears in the current request, but it was not part of the previous request input, so it is fresh input on this request and becomes cacheable only for later requests.

## OpenAI

### Documented Mechanics

OpenAI prompt caching is automatic on supported models. OpenAI's public API docs do not describe an explicit cache-write fee. [O1] The Dari router catalog nevertheless exposes model-specific cache-write rates for GPT-5.6 variants, and the calculator treats those deploy-versioned rates as authoritative pricing inputs for those presets.

OpenAI caches prompts of at least 1,024 tokens. Cache accounting starts at the first 1,024 tokens and increases in 128-token increments for the longest previously computed matching prefix. [O1] [O2]

Cached token usage is reported in `usage.prompt_tokens_details.cached_tokens` for API responses that expose prompt token details. [O1] [O3]

Cached prompts still count toward TPM rate limits; caching changes price and latency, not rate-limit accounting. [O1]

OpenAI prompt caching requires an exact repeated prefix and placement on an inference engine that has the relevant cache. The cookbook states that requests are routed using a hash of the first roughly 256 tokens, and that `prompt_cache_key` is combined with that hash to improve routing stickiness. [O2]

`prompt_cache_key` is a routing hint, not a deterministic cache guarantee. OpenAI says an engine can handle roughly 15 requests per minute per prefix and key combination; excess traffic can be distributed to additional machines, producing one-time misses on those machines. [O2]

The entire request prefix can contribute to caching, including messages, images, audio, tool definitions, and structured output schemas. Changing tool schemas, schema order, or other early request material can invalidate the cached prefix. [O2]

In-memory retention generally keeps cached prefixes active for 5 to 10 minutes of inactivity and up to a maximum of one hour. Extended prompt cache retention is available on some models through `prompt_cache_retention` and can keep cached prefixes active up to 24 hours. [O1]

OpenAI says manual cache clearing is not available. Prompt caches are not shared across organizations. [O1]

OpenAI Realtime prompt caching is also automatic and best-effort. Its docs warn that removing or changing earlier conversation content can bust the prefix cache, including truncation behavior. [O4]

### Calculator Mapping

The OpenAI preset policy applies:

- Minimum reusable prefix: `1,024` tokens.
- Cacheable-token rounding: floor to the 1,024 + 128-token boundary.
- Cache read price: model-specific cached-input price.
- Cache write price: the router catalog's model-specific rate when nonzero. Eligible cold requests write the full prompt; warm requests read the reusable prefix and write the fresh tail. Models with a zero catalog rate retain normal uncached-input billing with no separate write bucket.
- Hit probability default: `0.95`, assuming `prompt_cache_key` is chosen correctly.

Use a stable conversation, tenant, or workload key for `prompt_cache_key`. Do not use a per-request UUID, timestamp, or full-prompt hash, because that makes the key change on every turn and reduces routing stickiness. [O2] [R2]

The calculator does not model `prompt_cache_retention` directly. Longer retention should be reflected by increasing the request hit probability for workloads with long idle gaps.

### Known Uncertainty

OpenAI does not publish a guaranteed hit probability. Public reports and local benchmarks show occasional full misses and shorter-prefix hits even when prefixes and keys are stable. [B1] [R1] [R3] [R4]

Some public reports are integration-specific. Zero-cache behavior can come from wrapper libraries not forwarding `prompt_cache_key`, changing hidden request shape, file or multimodal payload handling, or model-specific rollout issues. [R3] [R4] [R5]

The GPT-5.6 cache-write rates come from Dari's deploy-versioned router catalog rather than the cited public prompt-caching docs. If public billing semantics or provider telemetry disagree, update the catalog and calculator together.

## Anthropic

### Documented Mechanics

Anthropic supports automatic prompt caching and explicit cache breakpoints. For typical multi-turn chat, Anthropic recommends top-level automatic caching, which places a cache breakpoint at the last cacheable block and moves it forward as the conversation grows. [A1]

The cacheable prefix includes request components in this order: tools, system, then messages. Earlier changes invalidate later matching. [A1]

Explicit cache writes occur at cache breakpoints. Anthropic says each breakpoint is identified by the exact cumulative hash of all content up to that point. On reads, Anthropic checks the breakpoint and then walks backward one content block at a time, up to around 20 blocks, looking for a previously cached prefix. [A1]

A request can contain up to four explicit cache breakpoints. Additional breakpoints control what can be cached independently, but breakpoints themselves do not add cost; cost depends on cache-write, cache-read, and uncached-input token counts. [A1]

The default cache lifetime is 5 minutes. Anthropic also supports a 1-hour cache duration on supported surfaces and models with `ttl: "1h"`. [A1]

Anthropic pricing distinguishes cache writes, cache reads, and uncached input. The documented multipliers are 1.25x base input price for 5-minute cache writes, 2x base input price for 1-hour cache writes, and 0.1x base input price for cache reads. [A1]

Anthropic exposes usage fields for `cache_creation_input_tokens`, `cache_read_input_tokens`, and regular `input_tokens`. [A1]

Minimum cacheable prompt length is model- and platform-specific. On Anthropic's documented Claude API surfaces, current examples include 1,024 tokens for Claude Opus 4.8, Claude Sonnet 5, Claude Sonnet 4.6, Claude Sonnet 4.5, and several older Opus/Sonnet models; 4,096 tokens for Claude Opus 4.6, Claude Opus 4.5, and Claude Haiku 4.5; 2,048 tokens for Claude Mythos Preview, Claude Opus 4.7, and Claude Haiku 3.5; and 512 tokens for Claude Fable 5 and Claude Mythos 5. Shorter marked content is processed normally without an error and with zero cache read/write tokens. [A1]

Cache entries become available only after the first response begins. Parallel requests sent before the first response starts should not assume they can read the just-created cache entry. [A1]

Anthropic rate-limit accounting distinguishes input tokens after the last cache breakpoint, cache creation tokens, and cache read tokens. Cache reads do not count against input-token-per-minute limits for most models, while Claude Haiku 3.5 is documented as an exception. [A2]

Anthropic cache diagnostics can report which previous request a cache hit matched, through beta diagnostic fields. [A3]

### Calculator Mapping

The Anthropic preset policy models automatic multi-turn caching, not custom breakpoint placement.

- Minimum reusable prefix: model preset value.
- Cacheable-token rounding: none modeled beyond provider tokenization and the model minimum.
- Cache read price: 0.1x base input price via the preset cached-input price.
- Cache write price: 1.25x base input price for 5-minute mode, or 2x for 1-hour mode.
- Hit probability default: `0.99` for serialized warm conversations above the model threshold.

On a warm hit, the calculator charges the readable prefix at the cache-read price and charges the new request tail as cache creation under automatic caching, because that tail is written forward for later turns. On a miss, it charges the current cacheable request as cache creation when the request is above the model threshold. The explicit `No Cache` baseline uses standard input pricing instead of cache-write pricing. [A1]

The calculator avoids custom breakpoint controls on purpose. For the intended chat-switching use case, the useful approximation is "everything up to the previous request input is attempted as cacheable," with the hit slider covering TTL gaps, eviction, changed prefixes, and concurrency.

### Known Uncertainty

Anthropic's documented matching rules are more deterministic than OpenAI's routing hints, but hits are still not useful to model as a hard guarantee. Prefix edits, prompts under the model threshold, image/tool changes, TTL expiry, concurrent first requests, platform differences, and workspace isolation can produce misses. [A1] [A2]

Public reports have noted threshold surprises or platform-specific behavior. Treat those as cautionary integration evidence and prefer the official model/platform threshold table when configuring presets. [R6]

## Fireworks

### Documented Mechanics

Fireworks says prompt caching is enabled by default for all Fireworks models and deployments. For serverless models, cached prompt tokens receive a discount that defaults to 50%, with exact discounts varying by model; dedicated deployments can have cached tokens priced close to free depending on deployment economics. [F1]

Fireworks caching is exact-prefix based. Static prefix material should come first and request-specific content last. Tools are considered part of the prompt for caching. [F1]

Fireworks says a single-token difference can invalidate the cache chain from that point onward. When a prompt arrives, Fireworks reuses the longest prefix already present in cache, processes the rest normally, and stores the entire prompt for future reuse. [F1]

Fireworks prompt caching only works within one replica. The docs recommend using `user` or `x-session-affinity` to improve replica stickiness. For Chat Completions, the API also exposes `prompt_cache_key`; Fireworks documents `prompt_cache_key` as taking priority over `user` for prompt-cache routing. [F1] [F2]

Fireworks exposes cache isolation and reset controls through `x-prompt-cache-isolation-key`, request-body `prompt_cache_isolation_key`, and `reset_prompt_cache`. [F1] [F2]

Fireworks documents response metrics for prompt tokens and cached prompt tokens. Non-streaming responses include metrics in headers, streaming responses can include metrics in the body when `perf_metrics_in_response` is enabled, and the Responses API also reports cached tokens under `prompt_tokens_details.cached_tokens`. [F2] [F3] [F4]

Fireworks says cached prompts last at least several minutes and may last up to several hours, with older entries evicted first. Outputs are generated independently and are not cached. [F1]

Fireworks serverless pricing has separate input, cached-input, and output rates. The public docs do not specify an Anthropic-style write surcharge, a minimum cacheable prompt length, or a token rounding increment. [F1] [F5]

Batch inference is priced differently and can also use prompt caching. The calculator presets model Standard serverless Chat Completions, not Batch API, Priority, Fast, or dedicated-deployment economics. [F5] [F6]

### Calculator Mapping

The Fireworks preset policy applies:

- Minimum reusable prefix: no documented minimum modeled.
- Cacheable-token rounding: no documented increment modeled.
- Cache read price: model-specific cached-input price.
- Cache write price: none modeled.
- Hit probability default: `0.88`, based on local serverless benchmarks across GLM 5.2 and DeepSeek V4-Pro.

The default is lower than OpenAI and Anthropic because Fireworks explicitly documents replica-local caching. Stable affinity improves odds but does not make hits guaranteed. [F1] [F2] [B2]

### Known Uncertainty

Fireworks does not publish a guaranteed hit rate. Local 400-request-per-model tests measured roughly `0.93` substantial-prefix request hits for GLM 5.2 and `0.84` for DeepSeek V4-Pro with stable `prompt_cache_key`. Those observations are useful defaults, not provider commitments. [B2]

Because Fireworks does not document a minimum or rounding rule, the calculator intentionally does not invent one. If Fireworks later documents minimums or increments, update both the presets and this file.

## Meta

### Documented Mechanics

Meta's Muse Spark 1.1 announcement introduces the public-preview Meta Model API and its OpenAI-compatible surface, but it does not document prompt-cache matching, minimums, rounding, retention, routing affinity, or cache-write pricing. [M1]

### Calculator Mapping

The Meta preset uses the router catalog's input, cached-input, and output prices and defaults the request hit probability to `0.96`. That prior comes from 48 cache reads across 50 follow-up requests in a local 25-agent Pi benchmark. The first request in each projected switched conversation remains cold; the probability applies only after a reusable prefix exists. [B3]

The calculator applies the generic longest-prefix cost path with no assumed minimum, rounding increment, or write surcharge. Those are modeling assumptions, not documented Meta behavior, and the hit-probability slider remains editable.

### Known Uncertainty

The Meta Model API is in public preview and the public launch material does not currently provide cache mechanics or a hit-rate guarantee. The `0.96` default is a workload-specific prior from large, stable prompts at minimal thinking; remeasure for materially different prompt sizes, cadence, or reasoning levels.

## References

### OpenAI

- [O1] OpenAI API docs, Prompt caching: <https://developers.openai.com/api/docs/guides/prompt-caching>
- [O2] OpenAI Cookbook, Prompt Caching 201: <https://developers.openai.com/cookbook/examples/prompt_caching_201>
- [O3] OpenAI pricing page: <https://developers.openai.com/api/docs/pricing>
- [O4] OpenAI API docs, Realtime costs and prompt caching: <https://developers.openai.com/api/docs/guides/realtime-costs>

### Anthropic

- [A1] Anthropic docs, Prompt caching: <https://platform.claude.com/docs/en/build-with-claude/prompt-caching>
- [A2] Anthropic docs, Rate limits: <https://platform.claude.com/docs/en/api/rate-limits>
- [A3] Anthropic docs, Cache diagnostics: <https://platform.claude.com/docs/en/build-with-claude/cache-diagnostics>

### Fireworks

- [F1] Fireworks docs, Prompt caching: <https://docs.fireworks.ai/guides/prompt-caching>
- [F2] Fireworks API reference, Chat Completions: <https://docs.fireworks.ai/api-reference/post-chatcompletions>
- [F3] Fireworks serverless overview: <https://docs.fireworks.ai/serverless/overview>
- [F4] Fireworks docs, Responses API: <https://docs.fireworks.ai/guides/response-api>
- [F5] Fireworks serverless pricing: <https://docs.fireworks.ai/serverless/pricing>
- [F6] Fireworks docs, Batch inference: <https://docs.fireworks.ai/guides/batch-inference>

### Meta

- [M1] Meta, Introducing Muse Spark 1.1: <https://ai.meta.com/blog/introducing-muse-spark-meta-model-api/>

### Local Benchmarks

- [B1] OpenAI and Anthropic local benchmark notes: [benchmarks/cache-benchmark.md](./benchmarks/cache-benchmark.md)
- [B2] Fireworks local benchmark notes: [benchmarks/fireworks-cache-benchmark.md](./benchmarks/fireworks-cache-benchmark.md)
- [B3] Meta Muse Spark local benchmark notes: [benchmarks/meta-muse-spark-cache-benchmark.md](./benchmarks/meta-muse-spark-cache-benchmark.md)

### Public Reports And Implementation Issues

- [R1] OpenAI community thread, irregular prompt caching behavior: <https://community.openai.com/t/prompt-caching-doesnt-seem-to-work-regularly/1313946>
- [R2] Nanobot issue, stable `prompt_cache_key` guidance: <https://github.com/HKUDS/nanobot/issues/2440>
- [R3] OpenAI Agents Python issue, file inputs affecting cache coverage: <https://github.com/openai/openai-agents-python/issues/2784>
- [R4] Vercel AI issue, prompt-cache integration behavior: <https://github.com/vercel/ai/issues/7908>
- [R5] OpenAI community thread, model-specific `prompt_cache_key` reports: <https://community.openai.com/t/prompt-cache-key-seems-inconsistent-works-better-on-gpt-4o-than-gpt-5/1362333>
- [R6] Anthropic SDK Python issue, reported threshold mismatch: <https://github.com/anthropics/anthropic-sdk-python/issues/1194>
