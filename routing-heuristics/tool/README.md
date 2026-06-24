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

## What It Models

- Stay cached on the current model.
- Switch cold to a candidate model.
- Switch to a candidate model and let that model warm from the second future turn onward.
- Partial candidate cache hit as an exploratory curve.
- Current-model no-cache baseline.

Inputs are deliberately explicit: cached prefix tokens, new input tokens per future turn, billed output tokens per future turn, serialized assistant tokens per future turn, future turn count, cache hit probabilities, Anthropic cache-write TTL, and editable per-million-token pricing.

The cache hit sliders are request-level probabilities, not token-weighted cached fractions. A value like `95%` means the model expects about 95 of 100 similar warm requests to report a cache read. The calculator uses that probability to compute an expected cost:

```text
P(hit) * cost_if_prefix_hits + P(miss) * cost_if_prefix_misses
```

For a single request, cache usage is discrete: if the provider misses a prefix entirely, no cached-token discount is applied for that prefix. Partial hits can still happen when a shorter previously written prefix is found, but the provider reports the concrete cached-token count for that request.

## Conversation Turn Accounting

Each future generation request is modeled as sending the full serialized conversation prefix again. For turn `t`, request input is:

```text
cached_prefix_so_far + t * new_input_tokens + (t - 1) * serialized_assistant_tokens
```

The cache-readable prefix is more conservative:

```text
turn 1: cached_prefix_so_far
turn t > 1: cached_prefix_so_far + (t - 1) * new_input_tokens + (t - 2) * serialized_assistant_tokens
```

That is intentional. A provider can only read cache entries for prefixes that appeared in earlier request inputs. The assistant output from the immediately previous request is present in the current request, but it was not present in the previous request input, so it is paid as fresh input on this request and can only become cached for later turns.

Historical cost before the branching point is treated as sunk cost for the default switch-vs-stay comparison. Use imported telemetry to seed the observed cached prefix at the branching point.

## Provider Assumptions

OpenAI cache estimates apply the documented 1,024-token minimum and 128-token increment accounting. Built-in OpenAI presets use standard-tier, standard-context pricing for GPT-5.5, GPT-5.4, and GPT-5.4 Mini. The calculator assumes `prompt_cache_key` is already set correctly for the traffic shape being modeled. OpenAI hits are still best-effort, so the default request hit probability is `95%` to represent residual routing, eviction, overflow, and prefix-stability uncertainty after correct keying. Measure it from telemetry when possible. Do not use a per-request UUID or full-prompt hash as the key.

Anthropic estimates assume automatic prompt caching for multi-turn conversations, not custom breakpoint placement. Built-in Anthropic presets cover Claude Opus 4.8, Sonnet 4.6, and Haiku 4.5. Conceptually, the readable cache is the prefix that appeared in prior request inputs. Anthropic cache misses create cache writes at the current automatic breakpoint, and later turns can read those entries if the prefix remains identical and the TTL has not expired. The default request hit probability is `99%` for serialized warm conversations above the model's cache threshold.

Reasoning or thinking strength is modeled through token counts, not a separate multiplier. Set `Billed Output Tokens Per Turn` to visible output plus any billed reasoning/thinking tokens expected for that effort level. Set `Serialized Assistant Tokens Per Turn` to the assistant tokens that will actually be sent back in later requests. If hidden reasoning is not serialized, this can be lower than billed output. If Anthropic thinking blocks are preserved in later context, include them here.

## Cache Benchmark Harness

`scripts/cache-benchmark.ts` runs cost-capped provider probes and reports both request-level hit rate and token-weighted cached fraction.

```bash
# Fill in .env first, then run:
bun run bench:cache
```

Useful knobs:

```bash
CACHE_BENCH_PROVIDERS=openai,anthropic
CACHE_BENCH_SCENARIOS=conversation-key
CACHE_BENCH_SAMPLES=30
CACHE_BENCH_WARMUPS=2
CACHE_BENCH_PREFIX_TOKENS=5000
CACHE_BENCH_DELAY_MS=0
OPENAI_MODEL=gpt-4.1-mini
OPENAI_PROMPT_CACHE_KEY=cache-bench-conversation
OPENAI_PROMPT_CACHE_RETENTION=24h
ANTHROPIC_MODEL=claude-sonnet-4-5
ANTHROPIC_CACHE_TTL=5m
```

The benchmark uses growing multi-turn conversations. The default `conversation-key` scenario sends a stable OpenAI `prompt_cache_key`. Optional controls are available: `conversation-no-key` omits the key, and `dynamic-prefix-key` intentionally changes the leading prefix and should miss. Anthropic uses top-level automatic `cache_control`, not custom block breakpoints.

## Usage Import Samples

Sample responses live in `public/samples/`:

- `openai-chat-cached.json`
- `openai-multiturn-conversation.json`
- `openrouter-chat-cached.json`
- `openrouter-multiturn-conversation.json`
- `baseten-chat-cached.json`
- `anthropic-messages-cache.json`

The importer reads common usage fields including `prompt_tokens_details.cached_tokens`, `input_tokens_details.cached_tokens`, `cache_read_input_tokens`, and `prompt_cache_hit_tokens`.

## Embed Shape

```html
<script type="module" src="/assets/dari-cache-cost-widget.js"></script>
<dari-cache-cost-curve
  current-model="openai/gpt-5.4"
  candidate-model="anthropic/claude-sonnet-4-6"
  stable-prefix-tokens="48000"
  new-input-tokens="1200"
  output-tokens="1800"
  assistant-tokens="1800"
  turns="12"
  current-hit-rate="0.95"
  candidate-hit-rate="0.99">
</dari-cache-cost-curve>
```
