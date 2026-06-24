# Calculator Model For Routing Graphs

Last updated: 2026-06-23.

The calculator should answer questions like: "If this conversation has N prior tokens that may be cached on the current model, when is switching to another model cheaper or more expensive?"

## Core Principle

Separate observed accounting from forward estimation. Observed API responses should be billed from provider usage fields. Forward-looking graphs should use provider-specific cache eligibility and retention rules, and should label uncertain assumptions. Sources: [OAI-RESP-CREATE], [OAI-CHAT-CREATE], [ANTH-PC], [BASE-MODEL-APIS].

Cache tokens are a subset of input/prompt tokens for OpenAI-compatible accounting. They are not extra tokens. Sources: [OAI-RESP-CREATE], [OAI-CHAT-CREATE], [BASE-MODEL-APIS].

Anthropic accounting is different because cache writes and reads are separate usage buckets. `input_tokens` is only uncached input after the last breakpoint, while cache creation and cache reads are separate fields. Sources: [ANTH-PC], [ANTH-RATE].

## State To Store Per Request

Store provider, endpoint family, model ID, organization/workspace/project scope if known, region if known, service tier, retention mode, and timestamp. These values affect cache reuse or pricing in at least one provider. Sources: [OAI-PC], [OAI-PRICING], [ANTH-PC], [BASE-MODEL-APIS].

Store token boundaries for stable prefix segments: tools, schemas, system/developer messages, prior messages, current user message, and generated assistant output. OpenAI and Baseten are prefix/KV-cache oriented, and Anthropic explicitly orders cacheable content as tools, system, messages. Sources: [OAI-PC], [ANTH-PC], [BASE-BIS].

Store hashes of cache-breaking request-shape inputs: tools, structured-output schemas, image detail settings, model options, thinking/reasoning controls, and chat-template-specific settings. These inputs are documented cache breakers for OpenAI or Anthropic and are plausible cache identity inputs for Baseten because Baseten uses tokenized prompt overlap. Sources: [OAI-PC], [OAI-COOKBOOK], [ANTH-PC], [BASE-BIS].

Store observed usage fields exactly as returned. For OpenAI Responses this includes `input_tokens_details.cached_tokens`; for OpenAI Chat it includes `prompt_tokens_details.cached_tokens`; for Anthropic it includes `cache_creation_input_tokens`, `cache_read_input_tokens`, `input_tokens`, and optional `cache_creation` TTL details. Sources: [OAI-RESP-CREATE], [OAI-CHAT-CREATE], [ANTH-PC].

For Baseten Chat Completions, store `usage.prompt_tokens_details.cached_tokens`; for Baseten Anthropic Messages beta, store `usage.cache_read_input_tokens`. Sources: [BASE-CHAT-REF], [BASE-MESSAGES-REF].

## Provider Estimators

### OpenAI

OpenAI deterministic eligibility upper bound:

```text
eligible_cached_prefix_tokens(prefix_tokens):
  if prefix_tokens < 1024:
    return 0
  return 1024 + floor((prefix_tokens - 1024) / 128) * 128
```

This formula models the documented 1024-token floor and 128-token increments, but it is only an upper bound because actual hits are best-effort and depend on retention, exact prefix match, routing locality, backend load, and cache expiry. Sources: [OAI-BLOG], [OAI-PC], [OAI-COOKBOOK].

OpenAI estimated cost:

```text
cached_input_tokens =
  min(eligible_cached_prefix_tokens(stable_prefix_tokens), total_input_tokens)
  * estimated_hit_probability

uncached_input_tokens = total_input_tokens - cached_input_tokens

cost =
  uncached_input_tokens * input_rate
+ cached_input_tokens   * cached_input_rate
+ output_tokens         * output_rate
```

Source: [OAI-PRICING].

Set `estimated_hit_probability` to 1 only for a "best possible hit" scenario or when recent telemetry proves the prefix is hitting. Use a lower default if the UI is forecasting outside the 5-10 minute in-memory window, above the roughly 15 RPM per prefix/key locality guideline, after compaction, or with dynamic content near the front. Sources: [OAI-PC], [OAI-COOKBOOK].

OpenAI cached tokens still count toward TPM rate limits, so a cost graph and a rate-limit graph need separate accounting. Source: [OAI-PC].

### Anthropic

Anthropic deterministic simulation needs breakpoint positions and TTL. For each request, determine the requested breakpoint `C`, the highest prior cache hit `A` found at the breakpoint or within the 20-block lookback window, and any 1-hour breakpoint `B` if TTLs are mixed. Source: [ANTH-PC].

For one TTL:

```text
cache_read_tokens   = A
cache_write_tokens  = C - A
uncached_input_tail = tokens_after_last_breakpoint

cost =
  cache_read_tokens   * cache_read_rate
+ cache_write_tokens  * selected_cache_write_rate
+ uncached_input_tail * base_input_rate
+ output_tokens       * output_rate
```

Source: [ANTH-PC].

For mixed 1-hour and 5-minute TTLs, use Anthropic's `A`, `B`, `C` model:

```text
cache_read_tokens = A
one_hour_write_tokens = B - A
five_min_write_tokens = C - B
```

Source: [ANTH-PC].

If the prefix at a breakpoint is below the model/platform minimum, set read and write tokens to zero for that breakpoint and charge the input normally. Source: [ANTH-PC].

For debugging mode, support Anthropic cache diagnostics by retaining the previous response `id` and surfacing divergence results beside `cache_read_input_tokens`. Source: [ANTH-DIAG].

### Baseten Model APIs

Baseten deterministic estimate from public docs is not possible. Public docs prove discounted cached-input pricing, automatic participation, and usage field names, but they do not publish TTL, minimums, cache key, granularity, or eviction policy. Sources: [BASE-MODEL-APIS], [BASE-CHAT-REF], [BASE-MESSAGES-REF], [BASE-CHANGELOG], [BASE-BIS].

When actual Baseten usage includes cached tokens:

```text
uncached_input_tokens = prompt_tokens - cached_input_tokens

cost =
  uncached_input_tokens * input_rate
+ cached_input_tokens   * cache_input_rate
+ output_tokens         * output_rate
```

Sources: [BASE-MODEL-APIS], [BASE-PRICING].

For Baseten Messages beta:

```text
cached_input_tokens = usage.cache_read_input_tokens
```

Do not derive uncached input by subtracting `cache_read_input_tokens` from `input_tokens` until live responses prove whether Baseten's Messages beta uses total-input accounting or Anthropic-style uncached-tail accounting. Source: [BASE-MESSAGES-REF].

When actual Baseten usage does not include cached tokens, expose an assumption:

```text
cached_input_tokens =
  repeated_prefix_tokens * assumed_baseten_hit_rate
```

The UI should label this as an assumption, not a documented provider rule. Sources: [BASE-MODEL-APIS], [BASE-BIS].

## Switching Model Comparison

For an incumbent model with cache and a candidate model that may be cold:

```text
incumbent_cost =
  cost(provider=A, model=A, cached_tokens=observed_or_estimated_A)

candidate_cost =
  cost(provider=B, model=B, cached_tokens=observed_or_estimated_B)

switch_is_cheaper = candidate_cost < incumbent_cost
```

No source found documents cache portability across OpenAI, Anthropic, and Baseten, so `observed_or_estimated_B` should default to zero when switching providers. Sources: [OAI-PC], [ANTH-PC], [BASE-MODEL-APIS].

No source found documents cache portability across the requested Baseten model slugs, so switching between GLM 5.2, DeepSeek V4-Pro, and Nemotron 3 Ultra should default to zero candidate cached tokens. Source: [BASE-MODEL-APIS].

OpenAI-to-OpenAI model switching and Anthropic-to-Anthropic model switching should also default to cold unless live telemetry shows hits on the target model. Provider docs describe cache behavior for requests to supported models, but do not document cross-model cache sharing. Sources: [OAI-PC], [ANTH-PC].

## Graph Inputs

Useful graph axes:

- `turn_count`: number of prior turns.
- `stable_prefix_tokens`: tokens shared with prior request prefix.
- `new_turn_tokens`: new user and assistant tokens appended after the stable prefix.
- `candidate_output_tokens`: expected output tokens for the next response.
- `time_since_cache_write`: retention-sensitive.
- `cache_hit_probability`: especially important for OpenAI and Baseten.
- `anthropic_breakpoint_spacing`: important when message-block growth approaches the 20-block lookback limit.

Sources: [OAI-PC], [OAI-COOKBOOK], [ANTH-PC], [BASE-BIS].

## UI Warnings To Show

Show "Observed" when using returned usage fields. Show "Estimated" when applying provider eligibility rules. Show "Assumed" when applying a user-selected hit rate for Baseten or for OpenAI best-effort routing. Sources: [OAI-PC], [ANTH-PC], [BASE-MODEL-APIS].

Warn when dynamic content appears before stable content, because OpenAI and Anthropic both require stable prefix material for cache hits, and Baseten's KV-aware routing is token-prefix oriented. Sources: [OAI-PC], [ANTH-PC], [BASE-BIS].

Warn when a conversation is compacted or truncated near the beginning, because it changes the prefix and can break OpenAI and Anthropic cache hits. Source: [OAI-COOKBOOK].

Warn for Anthropic when more than 20 blocks have been appended since the last known cache write and no intermediate breakpoint exists. Source: [ANTH-PC].

Warn for Baseten when cached-token usage fields are missing or null, because Baseten's changelog says counts should be visible but model examples may show null prompt-token detail fields. Sources: [BASE-CHANGELOG], [BASE-GLM52].
