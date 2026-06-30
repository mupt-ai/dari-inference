# Fireworks Cache Benchmark Run

Local Fireworks benchmark run for rough calculator hit-rate defaults.

Run shape:

- Provider: Fireworks serverless Chat Completions
- Scenario: `conversation-key`
- Cache affinity: stable `prompt_cache_key`
- Models: `accounts/fireworks/models/glm-5p2`, `accounts/fireworks/models/deepseek-v4-pro`
- Independent cache keys: 20 per model
- Measured turns per key: 20
- Warmups per key: 2
- Total measured requests: 400 per model
- Stable prefix target: 5,000 approximate tokens
- Output cap: 1 token
- Substantial-prefix hit threshold: `cachedTokens / inputTokens >= 0.5`

Raw JSONL files were written to `/tmp/dari-cache-bench-large/` during the run and are not intended as committed artifacts.

## Summary

| Model | Samples | Any Cached Tokens | Substantial Prefix Hit Rate | Approx 95% Wilson Interval | Token-Weighted Cached Fraction | Mean Input Tokens | Mean Cached Tokens | p50 Latency | p95 Latency |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| GLM 5.2 | 400 | 371 / 400 | 92.8% | 89.8%-94.9% | 91.9% | 3,790 | 3,484 | 922ms | 2,374ms |
| DeepSeek V4-Pro | 400 | 337 / 400 | 84.3% | 80.4%-87.5% | 83.6% | 3,833 | 3,202 | 802ms | 2,048ms |

## Per-Key Spread

Each entry below is one independent cache key with 20 measured requests.

| Model | Min Key Hit Rate | Median Key Hit Rate | Max Key Hit Rate | Per-Key Hit Rates |
| --- | ---: | ---: | ---: | --- |
| GLM 5.2 | 90% | 90% | 100% | 90%, 95%, 95%, 95%, 90%, 90%, 90%, 90%, 95%, 90%, 95%, 100%, 90%, 90%, 95%, 90%, 90%, 95%, 95%, 95% |
| DeepSeek V4-Pro | 40% | 90% | 95% | 90%, 90%, 85%, 85%, 90%, 95%, 50%, 90%, 90%, 95%, 95%, 90%, 90%, 90%, 40%, 75%, 80%, 90%, 85%, 90% |

## Notes

- GLM 5.2 was stable across keys: every independent key landed between 90% and 100% substantial-prefix hits.
- DeepSeek V4-Pro had a lower aggregate hit rate because a few independent keys had clustered misses. This suggests the misses are not purely iid request noise; cache placement or routing can vary by session/key.
- In this keyed run, `any cached tokens` and `substantial prefix hit` were identical for both models. In earlier controls with a dynamic leading prefix, Fireworks sometimes reported tiny cached prefixes, so substantial-prefix hit rate remains the safer calculator metric.
- These are provider observations from one local run, not contractual guarantees. Fireworks does not publish a hit-rate guarantee.

## Calculator Implication

For Fireworks serverless traffic with a stable `prompt_cache_key`, a rough default around `0.85-0.90` is defensible across these two tested models. If model-specific defaults are used, this run supports approximately:

- GLM 5.2: `0.93`
- DeepSeek V4-Pro: `0.84`

Keep the user-facing hit-rate slider because prefix instability, missing affinity keys, cache age, replica-local routing, eviction, deployment differences, and model-specific behavior can move the observed rate materially.
