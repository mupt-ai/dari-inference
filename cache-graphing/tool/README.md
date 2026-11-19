# Cache Cost Curve Tool

Browser calculator for comparing the cumulative cost of staying on a cached conversation versus switching to another model.

## Run Locally

```bash
bun install
bun run dev
```

The app has two entry points:

- `index.html` is the full interactive calculator.
- `embed.html` demonstrates the embeddable `<dari-cache-cost-curve>` custom element.

## Deployment

CI builds this app with `--base=/cache-cost-curve/` and deploys `dist/` to the existing landing-page GCS bucket under `cache-cost-curve/`. The prod URL is:

https://dari.dev/cache-cost-curve/

## What It Models

- Stay cached on the current model.
- Switch Always Cold on a candidate model.
- Switch to a candidate model and let that model warm from the second future turn onward.
- Current-model no-cache baseline.

Inputs are deliberately explicit. The branch prefix is shared because both the current path and switched path send the same prior conversation at the branch point; the current model may read it from cache, while the switch candidate pays it cold on turn 1. The current cached model and switch candidate still have their own new input tokens per future turn, billed output tokens per future turn, and serialized assistant tokens per future turn. That keeps model-specific reasoning-token billing and hidden-vs-serialized thinking assumptions visible without implying a separate candidate cache exists before the switch.

Built-in model IDs, labels, defaults, and average output-token estimates come from [`dari-backend/config/router-model-catalog.json`](../../dari-backend/config/router-model-catalog.json) at build time. Provider-specific context windows, pricing, Fast Mode pricing, and supported thinking levels come from [`dari-backend/config/provider-model-mappings.json`](../../dari-backend/config/provider-model-mappings.json). Selecting a model or thinking level applies its catalog output-token estimate to `Billed Output Tokens Per Turn`; that field remains editable. Selecting Fast Mode applies the provider mapping's Fast Mode rates. Custom-rate presets remain available for OpenAI and Anthropic.

The chart can use either future turns or reusable prefix tokens as its x-axis. Future-turn mode fixes the branch-prefix input and shows how cumulative cost evolves as the future-turn count grows. Token mode fixes the future-turn horizon and sweeps the starting branch-prefix size from `0` to `Token Axis Max`, using the per-model turn-shape inputs to compute cumulative cost at each token count. Token mode reports the prefix ranges where `Switch Then Warm` is cheaper than `Stay Cached`; if no range wins, the range marker is omitted, and if every sampled prefix wins, it reports `All Prefix Sizes`.

The cache hit sliders are request-level probabilities, not token-weighted cached fractions. A value like `95%` means the model expects about 95 of 100 similar warm requests to report a cache read. The calculator uses that probability to compute an expected cost:

```text
P(hit) * cost_if_prefix_hits + P(miss) * cost_if_prefix_misses
```

For a single request, cache usage is discrete: if the provider misses a prefix entirely, no cached-token discount is applied for that prefix. Partial hits can still happen when a shorter previously written prefix is found.

## Conversation Turn Accounting

Each future generation request is modeled as sending the full serialized conversation prefix again. For each model-side shape and turn `t`, request input is:

```text
branch_prefix_tokens + t * new_input_tokens + (t - 1) * serialized_assistant_tokens
```

The cache-readable prefix is more conservative:

```text
turn 1: branch_prefix_tokens
turn t > 1: branch_prefix_tokens + (t - 1) * new_input_tokens + (t - 2) * serialized_assistant_tokens
```

That is intentional. A provider can only read cache entries for prefixes that appeared in earlier request inputs. The assistant output from the immediately previous request is present in the current request, but it was not present in the previous request input, so it is paid as fresh input on this request and can only become cached for later turns.

Historical cost before the branching point is treated as sunk cost for the default switch-vs-stay comparison.

## Provider Assumptions

Detailed provider mechanics, calculator mapping, known uncertainty, and source links live in [CACHING.md](./CACHING.md).

OpenAI cache estimates apply the documented 1,024-token minimum and 128-token increment accounting. Built-in OpenAI presets mirror the router catalog, including GPT-6.2 Sol, GPT-6.1 Terra, GPT-6.2 Astra, and GPT-6 Luna. GPT-6.2 Sol uses the catalog's `$2.50/M` cache-write rate in Standard Mode and `$5/M` rate in Fast Mode; eligible cold prompts and fresh tails after warm prefixes are counted as writes. The calculator assumes `prompt_cache_key` is already set correctly for the traffic shape being modeled. OpenAI hits are still best-effort, so the default request hit probability is `95%` to represent residual routing, eviction, overflow, and prefix-stability uncertainty after correct keying. Do not use a per-request UUID or full-prompt hash as the key.

Anthropic estimates assume automatic prompt caching for multi-turn conversations, not custom breakpoint placement. Built-in Anthropic presets mirror the router catalog. Conceptually, the readable cache is the prefix that appeared in prior request inputs. Anthropic cache misses create cache writes at the current automatic breakpoint, and later turns can read those entries when the prefix remains identical. The calculator does not simulate expiry by future turn; fold eviction, stale-cache gaps, and cadence uncertainty into the request hit probability when needed. The default request hit probability is `99%` for serialized warm conversations above the model's cache threshold.

Fireworks estimates assume Standard serverless cached-input pricing with stable cache-affinity routing. Built-in Fireworks presets mirror the router catalog, including Kimi K3, GLM 5.3, GLM 5.3 Flash, and DeepSeek V4.1 Flash 1017. Deprecated catalog models stay available to saved embeds but are hidden from the model pickers. Fireworks cache hits are replica-local, so the default request hit probability is `88%`, based on a 400-request-per-model local benchmark across GLM 5.2 and DeepSeek V4-Pro. Fireworks does not document an Anthropic-style write surcharge, cache-token minimum, or rounding increment, so the calculator does not apply them.

Meta Muse pricing comes from the router catalog. Meta's public Model API preview material does not yet document prompt-cache matching, minimums, rounding, retention, or affinity behavior, but a local 25-agent Pi benchmark measured 48/50 follow-up requests with cache reads. The calculator therefore uses `96%` as a workload-derived request hit prior while continuing to model no write surcharge, minimum, or rounding increment. Keep the slider editable because this is observed behavior, not a provider guarantee.

Reasoning or thinking strength is modeled through the catalog's output-token estimate, not a separate price multiplier. The selected thinking level updates `Billed Output Tokens Per Turn`; you can override it for a specific workload. The remaining built-in turn-shape defaults use `1200` new input tokens and `150` serialized assistant/thinking tokens per turn. Set `Billed Output Tokens Per Turn` to visible output plus any billed reasoning/thinking tokens expected for that effort level. Set `Serialized Assistant Tokens Per Turn` to the assistant tokens that will actually be sent back in later requests. If hidden reasoning is not serialized, this can be lower than billed output. If Anthropic thinking blocks are preserved in later context, include them here.

## Cache Benchmark Harness

`scripts/cache-benchmark.ts` runs cost-capped provider probes and reports request-level hit rate, substantial-prefix hit rate, and token-weighted cached fraction.

```bash
# Fill in .env first, then run:
bun run bench:cache
```

Useful knobs:

```bash
CACHE_BENCH_PROVIDERS=openai,anthropic,fireworks
CACHE_BENCH_SCENARIOS=conversation-key
CACHE_BENCH_SAMPLES=30
CACHE_BENCH_WARMUPS=2
CACHE_BENCH_PREFIX_TOKENS=5000
CACHE_BENCH_DELAY_MS=0
CACHE_BENCH_HIT_FRACTION_THRESHOLD=0.5
OPENAI_MODEL=gpt-4.1-mini
OPENAI_PROMPT_CACHE_KEY=cache-bench-conversation
OPENAI_PROMPT_CACHE_RETENTION=24h
ANTHROPIC_MODEL=claude-sonnet-4-5
ANTHROPIC_CACHE_TTL=5m
FIREWORKS_MODEL=accounts/fireworks/models/glm-5p2
FIREWORKS_PROMPT_CACHE_KEY=cache-bench-conversation
FIREWORKS_X_SESSION_AFFINITY=0
```

The benchmark uses growing multi-turn conversations. The default `conversation-key` scenario sends a stable OpenAI or Fireworks `prompt_cache_key`. Optional controls are available for key-based providers: `conversation-no-key` omits the key, and `dynamic-prefix-key` intentionally changes the leading prefix and should miss the substantial reusable prefix. Anthropic uses top-level automatic `cache_control`, not provider keying, so the harness only runs Anthropic for `conversation-key`. Fireworks can report tiny cached prefixes even when the large conversation prefix misses, so `substantialRequestHitRate` is the better binary metric for calculator hit-probability defaults.

## Embed Shape

The widget's frame colors and font can be set from the host page with `--dcc-ink`, `--dcc-muted`, `--dcc-faint`, `--dcc-bg`, `--dcc-panel`, `--dcc-rule`, `--dcc-rule-strong`, `--dcc-accent`, and `--dcc-font`.

```html
<script type="module" src="/assets/dari-cache-cost-widget.js"></script>
<dari-cache-cost-curve
  current-model="openai/gpt-6.2-sol"
  candidate-model="deepseek-ai/DeepSeek-V4.1-Flash-1017"
  current-thinking-level="medium"
  candidate-thinking-level="max"
  current-fast-mode="false"
  candidate-fast-mode="false"
  branch-prefix-tokens="48000"
  current-new-input-tokens="1200"
  current-output-tokens="236"
  current-assistant-tokens="150"
  candidate-new-input-tokens="1200"
  candidate-output-tokens="295"
  candidate-assistant-tokens="150"
  turns="12"
  token-axis-max="80000"
  chart-basis="turns"
  current-hit-rate="0.95"
  candidate-hit-rate="0.88"
  anthropic-write-mode="5m"
  current-input-rate="4"
  current-cached-input-rate="0.4"
  current-cache-write-rate="5"
  current-output-rate="20"
  candidate-input-rate="1.4"
  candidate-cached-input-rate="0.14"
  candidate-output-rate="4.4">
</dari-cache-cost-curve>
```
