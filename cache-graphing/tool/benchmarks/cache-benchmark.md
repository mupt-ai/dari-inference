# Cache Benchmark Run

Local benchmark run with `CACHE_BENCH_SCENARIOS=conversation-key`, `CACHE_BENCH_SAMPLES=30`, `CACHE_BENCH_WARMUPS=2`, and `CACHE_BENCH_PREFIX_TOKENS=5000`.

The OpenAI scenario used a stable `prompt_cache_key`. The Anthropic scenario used top-level automatic prompt caching with `ANTHROPIC_CACHE_TTL=5m`.

## Summary

| Provider | Scenario | Samples | Request Hit Rate | Token-Weighted Cached Fraction | Mean Input Tokens | Mean Cached Tokens | Mean Cache Creation Tokens | p50 Latency | p95 Latency |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| OpenAI | conversation-key | 30 | 0.967 | 0.932 | 4,059 | 3,785 | 0 | 509ms | 777ms |
| Anthropic | conversation-key | 30 | 1.000 | 0.994 | 4,676 | 4,646 | 26 | 1,886ms | 3,471ms |

## Notes

- OpenAI had one measured request with `cachedTokens=0`; the other 29 requests reported cached tokens.
- OpenAI cached-token counts moved in 128-token increments, matching the documented public accounting behavior.
- Anthropic reported cache reads on every measured request.
- Anthropic reported small cache-creation increments, about 27 tokens per measured turn, corresponding to the new conversation tail being written for future requests.
- These are provider observations from one local run, not contractual guarantees.

## Larger Keyed Pass

Second run with `CACHE_BENCH_SCENARIOS=conversation-key`, `CACHE_BENCH_SAMPLES=100`, `CACHE_BENCH_WARMUPS=2`, and `CACHE_BENCH_PREFIX_TOKENS=5000`.

| Provider | Scenario | Samples | Request Hit Rate | Token-Weighted Cached Fraction | Mean Input Tokens | Mean Cached Tokens | Mean Cache Creation Tokens | p50 Latency | p95 Latency |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| OpenAI | conversation-key | 100 | 0.950 | 0.918 | 4,969 | 4,559 | 0 | 579ms | 1,090ms |
| Anthropic | conversation-key | 100 | 1.000 | 0.996 | 5,621 | 5,599 | 19 | 1,844ms | 3,582ms |

For default calculator request-hit-probability assumptions, this supports using roughly `0.90-0.98` for correctly keyed OpenAI traffic and `0.98-1.00` for serialized Anthropic automatic-caching traffic, with benchmark measurements overriding both. These are request hit probabilities, not token-weighted cached fractions.

## Substantial Keyed Pass

Third run with `CACHE_BENCH_SCENARIOS=conversation-key`, `CACHE_BENCH_SAMPLES=200`, `CACHE_BENCH_WARMUPS=2`, and `CACHE_BENCH_PREFIX_TOKENS=5000`.

| Provider | Scenario | Samples | Request Hit Rate | Token-Weighted Cached Fraction | Mean Input Tokens | Mean Cached Tokens | Mean Cache Creation Tokens | p50 Latency | p95 Latency |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| OpenAI | conversation-key | 200 | 0.985 | 0.956 | 6,269 | 5,993 | 0 | 667ms | 1,333ms |
| Anthropic | conversation-key | 200 | 1.000 | 0.996 | 6,971 | 6,941 | 27 | 1,843ms | 4,024ms |

The OpenAI run had 3 full misses in 200 measured samples and several shorter-prefix hits. This reinforces expected-value modeling rather than treating correct `prompt_cache_key` as a deterministic full-prefix hit. The higher 200-sample token-weighted fraction likely reflects a warm, uninterrupted run with the same prefix/key pair; defaults should stay conservative enough for less controlled production traffic.

Updated request-hit-probability recommendation:

- OpenAI correctly keyed representative traffic: `0.95`, with `0.90` conservative and `0.98` optimistic.
- Anthropic serialized automatic caching above threshold: `0.99`, with benchmark measurements overriding.

## Public Reports And Anecdotes

These are not contractual guarantees, but they are useful sanity checks against the local benchmark.

### OpenAI

- Official docs say OpenAI routes requests by a hash of the initial prompt prefix, combines `prompt_cache_key` with that hash when provided, and may overflow requests for the same prefix/key above roughly 15 requests per minute to other machines. Docs also say exact prefix matches are required and cached prefixes can expire after inactivity. Source: <https://developers.openai.com/api/docs/guides/prompt-caching>
- Multiple developer-community threads describe irregular cache hits even with long stable prefixes. The common advice is to keep the first 1,024+ tokens identical, avoid dynamic objects near the start, keep requests close enough in time, and use a stable cache key. Sources: <https://community.openai.com/t/prompt-caching-doesnt-seem-to-work-regularly/1313946>, <https://community.openai.com/t/how-to-improve-caching-accuracy/1310904>
- A Reddit test reported 80-90% request hit rates after warmup across a small 10-call sample. That broadly matches the local 95% request-hit / 91.8% token-weighted result, but the sample is small and anecdotal. Source: <https://www.reddit.com/r/OpenAI/comments/1p85npp/i_tested_openais_prompt_caching_across_model/>
- A GitHub issue against OpenAI Agents reported text-only cache coverage around 96.7%, but adding a base64 file input caused one run to drop to 0% before repeating the same file restored about 90.3%. This supports treating non-text or changing multimodal/file payloads as cache-risky even with a key. Source: <https://github.com/openai/openai-agents-python/issues/2784>
- A Nanobot issue argues that hashing the full prompt into `prompt_cache_key` is harmful because it changes every turn. The issue recommends a stable conversation/session key, matching our calculator assumption. Source: <https://github.com/HKUDS/nanobot/issues/2440>
- Some OpenAI-community and framework issues report model-specific or integration-specific zero-cache behavior, especially around newer GPT-5-family models or provider wrappers not passing `prompt_cache_key`. Treat these as cautionary integration reports, not general platform guarantees. Sources: <https://community.openai.com/t/prompt-cache-key-seems-inconsistent-works-better-on-gpt-4o-than-gpt-5/1362333>, <https://github.com/vercel/ai/issues/7908>

### Anthropic

- Official docs describe automatic caching as the recommended mode for multi-turn conversations: one top-level `cache_control` field moves the cache point forward as the conversation grows. They also state exact matching is required and cache misses write the prefix once the response begins. Source: <https://platform.claude.com/docs/en/build-with-claude/prompt-caching>
- The docs' automatic multi-turn example matches the calculator's one-turn lag model: previous request input is read from cache, while the newest assistant output plus incoming user message are written for future requests. Source: <https://platform.claude.com/docs/en/build-with-claude/prompt-caching>
- A Reddit report found Anthropic silently returned zero cache read/write tokens when the prefix was below the model's minimum threshold, then became consistent at about 4,100+ tokens for that user's model. This supports keeping a minimum-token guard and not treating zeroes as proof that matching failed for routing reasons. Source: <https://www.reddit.com/r/ClaudeAI/comments/1sf2yrc/anthropic_prompt_caching_fails_silently_when_your/>
- A Make Community thread showed the expected explicit-breakpoint pattern: first request wrote about 5,411 cache creation tokens, second request read about 5,411 tokens. It also reported that changing earlier system text broke the intended transcript cache. Source: <https://community.make.com/t/issue-with-claude-prompt-caching/66226>
- An independent blog summarizes the same practical conclusion we are using: automatic caching is easier for chat-style multi-turn interactions, while explicit breakpoints are for manual large-block control. Source: <https://www.mager.co/blog/2026-04-29-claude-prompt-caching/>

### Calculator Implication

- OpenAI should remain an expected-value model even when `prompt_cache_key` is correct. Public reports and local measurements both show occasional full misses and partial/lower cached-token counts.
- Anthropic can default near 1.0 for serialized automatic-caching conversations above the minimum token threshold, but should still keep a slider because prefix edits, threshold misses, TTL expiry, concurrent warmup, inconsistent tools/images, and platform/workspace isolation can produce misses.
