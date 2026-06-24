# Baseten Model API KV Caching

Last updated: 2026-06-23.

## Evidence Status

Primary evidence comes from Baseten's Model API docs, Baseten API reference pages, Baseten's April 2026 changelog, Baseten's public pricing table, Baseten's BIS-LLM advanced-features docs, Baseten model-library pages for the requested models, and Baseten's GLM 5.2 serving writeup. Public evidence is sufficient for pricing, API usage fields, and automatic participation. It is not sufficient for exact cache determinism. Sources: [BASE-MODEL-APIS], [BASE-CHAT-REF], [BASE-MESSAGES-REF], [BASE-CHANGELOG], [BASE-PRICING], [BASE-BIS], [BASE-GLM52], [BASE-DEEPSEEK-V4], [BASE-NEMOTRON-ULTRA], [BASE-GLM52-BLOG].

## What Baseten Documents

Baseten Model APIs are OpenAI-compatible endpoints for high-performance LLMs. The examples use standard OpenAI clients pointed at `https://inference.baseten.co/v1`. Sources: [BASE-MODEL-APIS], [BASE-DEEPSEEK-V4], [BASE-NEMOTRON-ULTRA].

Baseten Model APIs support both OpenAI Chat Completions and Anthropic Messages API shapes. Baseten says Anthropic Messages support is beta and recommends OpenAI Chat Completions for production workloads. Sources: [BASE-MODEL-APIS], [BASE-MESSAGES-REF].

Baseten says Model APIs bill per million tokens, and that cached input tokens are prompt tokens served from the KV cache, billed at a discounted rate. Source: [BASE-MODEL-APIS].

Baseten says every Model API request participates in caching automatically, with no flags or opt-in steps. Source: [BASE-MODEL-APIS].

Baseten's April 16, 2026 changelog says cached input tokens are billed at discounted rates on Model APIs for all models except GPT-OSS, starting April 17, 2026. It also says pricing is applied automatically to the portion of each request that hits the KV cache, and cached-token counts are visible in every API response. Source: [BASE-CHANGELOG].

Baseten's BIS-LLM docs describe KV-aware routing as a stateful router in front of a worker pool. For each request, the frontend tokenizes the prompt, the router scores each worker against prompt tokens using a radix tree indexing every worker's KV cache, and the router balances cache likelihood against current worker load. Source: [BASE-BIS].

Baseten's GLM 5.2 writeup says its Model API uses KV-aware routing and prefill-decode disaggregation with NVIDIA Dynamo, plus Multi-Token Prediction and NVFP4 on Blackwell. This supports the inference-stack explanation, but it still does not publish public Model API cache-key, TTL, or billing-determinism rules. Source: [BASE-GLM52-BLOG].

The BIS-LLM docs and GLM 5.2 writeup are serving-stack evidence, not complete public contracts for every hosted Model API. Use them to understand likely mechanics, but do not infer exact TTLs, minimums, or billing determinism for public Model APIs from these sources alone. Sources: [BASE-BIS], [BASE-GLM52-BLOG].

## Requested Model Pricing

The Baseten pricing table lists `Input`, `Cache Input`, and `Output` columns per 1M tokens. Source: [BASE-PRICING].

| Baseten model | Baseten slug | Input / 1M | Cache input / 1M | Output / 1M | Cache discount vs input | Sources |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| GLM 5.2 | `zai-org/GLM-5.2` | $1.50 | $0.30 | $4.50 | 80.0% | [BASE-PRICING], [BASE-GLM52] |
| DeepSeek V4-Pro | `deepseek-ai/DeepSeek-V4-Pro` | $1.74 | $0.145 | $3.48 | 91.67% | [BASE-PRICING], [BASE-DEEPSEEK-V4] |
| NVIDIA Nemotron 3 Ultra | `nvidia/NVIDIA-Nemotron-3-Ultra-550B-A55B` | $0.60 | $0.12 | $2.40 | 80.0% | [BASE-PRICING], [BASE-NEMOTRON-ULTRA] |

Baseten's DeepSeek V4 page describes DeepSeek V4 as a preview of V4-Pro and V4-Flash with 1M context; its OpenAI-compatible sample uses the `deepseek-ai/DeepSeek-V4-Pro` model string. Source: [BASE-DEEPSEEK-V4].

Baseten's Nemotron 3 Ultra page describes the model as a 550B hybrid Mamba-Transformer MoE with 55B active parameters and 1M token context; its sample uses the `nvidia/NVIDIA-Nemotron-3-Ultra-550B-A55B` model string. Source: [BASE-NEMOTRON-ULTRA].

Baseten's GLM 5.2 page is the model-library page linked from the pricing table and is the source for the `zai-org/GLM-5.2` Model API entry. Sources: [BASE-PRICING], [BASE-GLM52].

## Usage Field Evidence

Baseten says cached-token counts are visible in every Model API response. Source: [BASE-CHANGELOG].

Baseten's Chat Completions API reference defines `usage.prompt_tokens_details.cached_tokens` as the number of tokens retrieved from cache. It also defines `stream_options.include_usage` for final streaming usage and `stream_options.continuous_usage_stats` for running token usage in each streaming chunk. Source: [BASE-CHAT-REF].

Baseten's Anthropic Messages beta API reference exposes `usage.input_tokens`, `usage.output_tokens`, and `usage.cache_read_input_tokens`. It does not expose Anthropic-style `cache_creation_input_tokens` or TTL write buckets in the shown schema. Source: [BASE-MESSAGES-REF].

There is still public evidence tension: Baseten's changelog and API reference say cached-token counts are visible, while GLM 5.2, DeepSeek V4, and Nemotron Ultra model-page sample responses show `prompt_tokens_details: null`. Treat model-page samples as stale or generic until verified, and make telemetry ingestion tolerant of missing detail fields. Sources: [BASE-CHANGELOG], [BASE-CHAT-REF], [BASE-GLM52], [BASE-DEEPSEEK-V4], [BASE-NEMOTRON-ULTRA].

## Unknowns That Matter For A Calculator

Baseten public docs do not state the exact cache key or hash inputs. Do not assume the cache key is only raw text; chat template rendering, tools, structured output schemas, model-specific options, or request parameters may affect the tokenized prompt. Sources: [BASE-MODEL-APIS], [BASE-BIS].

Baseten public docs do not state TTL, inactivity expiry, eviction policy, minimum prefix length, cache granularity, cross-region behavior, org/project isolation, or whether cache state survives worker scale-down. Sources: [BASE-MODEL-APIS], [BASE-CHANGELOG], [BASE-BIS].

Baseten's Chat Completions reference documents final streaming usage with `stream_options.include_usage` and running usage with `stream_options.continuous_usage_stats`. What remains unknown is whether cached-token counts appear reliably in every running usage update or only in final usage. Sources: [BASE-CHAT-REF], [BASE-DEEPSEEK-V4], [BASE-NEMOTRON-ULTRA].

Baseten public docs do not document cache portability across Baseten model slugs. Treat switching between GLM 5.2, DeepSeek V4-Pro, and Nemotron 3 Ultra as cold unless actual Baseten usage telemetry proves otherwise. Sources: [BASE-MODEL-APIS], [BASE-PRICING].

## Calculator Stance

Use this formula when actual usage telemetry has a cached-token count:

```text
uncached_input_tokens = prompt_tokens - cached_input_tokens

cost =
  uncached_input_tokens * input_rate
+ cached_input_tokens   * cache_input_rate
+ output_tokens         * output_rate
```

Sources: [BASE-MODEL-APIS], [BASE-PRICING], [BASE-CHANGELOG].

For Baseten Chat Completions, read cached tokens from `usage.prompt_tokens_details.cached_tokens` when present. For Baseten Messages beta, read cached tokens from `usage.cache_read_input_tokens`; do not assume whether `usage.input_tokens` is total input or an Anthropic-style uncached tail until verified with live responses, because the Baseten schema names the fields but does not explain that accounting relationship. Source: [BASE-MESSAGES-REF].

When telemetry is not available, expose cache-hit tokens as an assumption or estimated overlap rather than a deterministic provider rule. For example, the UI can show "Assume 60% of repeated prefix hits Baseten KV cache" and use that to compute a scenario, but it should not label the result as provider-guaranteed. Sources: [BASE-MODEL-APIS], [BASE-BIS].

For routing decisions, model Baseten cache as per-model and per-serving endpoint. Switching from one Baseten model slug to another should reset cached tokens to zero in the deterministic baseline. Source: [BASE-MODEL-APIS].

## Related Provider Cross-Checks

Z.ai's native GLM API documents automatic context caching, `usage.prompt_tokens_details.cached_tokens`, and separate GLM-5.2 cached-input pricing. This is useful evidence that GLM-family native APIs support caching, but it is not Baseten's public billing or routing contract. Sources: [ZAI-CACHE], [ZAI-PRICING].

DeepSeek's native API documents context caching on disk, enabled by default, with cache hits for overlapping prefixes and usage fields `prompt_cache_hit_tokens` and `prompt_cache_miss_tokens`. It also documents cache construction as best-effort, taking seconds, and automatic clearing after hours to days of non-use. This is useful background for DeepSeek-native behavior, but Baseten's DeepSeek V4-Pro endpoint uses Baseten Model API billing and schema. Sources: [DEEPSEEK-CACHE], [DEEPSEEK-PRICING].

NVIDIA's Nemotron 3 Ultra model card discusses deployment-level NVFP4 KV caching, chunked prefill, and speculative MTP, but it does not document a hosted API prompt-cache billing policy comparable to OpenAI, Anthropic, or Baseten Model APIs. Sources: [NVIDIA-NEMOTRON-CARD], [BASE-NEMOTRON-ULTRA].

## Open Questions For Live Validation Or Baseten Support

- Is `usage.prompt_tokens_details.cached_tokens` populated reliably in non-streaming, final streaming usage, and continuous streaming usage for Chat Completions?
- Is there a documented minimum prefix length or block granularity for cache billing?
- What is the cache TTL or eviction policy for public Model APIs?
- Are cache entries scoped by organization, API key, project, region, model slug, or worker pool?
- Do tools, structured-output schemas, chat-template kwargs, reasoning toggles, or sampling parameters change cache identity?
- Does `continuous_usage_stats` include cached-token counts before the final chunk, or only aggregate token counts?
- Does worker scale-down discard all KV cache state for a model endpoint?
