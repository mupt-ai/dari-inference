# Routing Cost Estimation (`cost.ts`)

This document explains how `estimateCandidateCosts` produces the per-candidate
cost signals the SLM selector uses to choose a model. It covers the OpenAI,
Anthropic, and Fireworks cache/cost heuristics and the edge cases each one
handles.

> **These are routing estimates, never billing.** They exist only to rank
> candidate models before selection. Actual spend is recorded separately from
> real provider usage. Because the router has not executed a candidate, it
> cannot know that candidate's exact token count or cache state — every number
> here is a deliberate approximation.

The per-provider cost model mirrors
[`cache-graphing/tool/src/core/calculator.ts`](../../cache-graphing/tool/src/core/calculator.ts).
Keep the two in sync: the minimums, cache multipliers, and hit probabilities
below must match the presets in `cache-graphing/.../pricing.ts`.

---

## What it produces

For each candidate model, `estimateCandidateCosts` returns a
`CandidateCostEstimate` with two cost signals:

| Field | Meaning |
| --- | --- |
| `est_input_cost_usd` | **Single-turn** input cost for the *next* request only, given current cache warmth. |
| `fixed_turn_cost_estimate.total_cost_usd` | **Projected** cost of committing to this model for a fixed `N`-turn agent loop from here (input **and** output), the selector's preferred cost signal. |

Plus context: `cache_state` (`warm`/`cold`), `warm_tokens`, `est_prompt_tokens`,
`output_cost_per_mtok`, and `pricing_known`. If pricing is unknown, both cost
numbers are `null` and `pricing_known` is `false` — a model missing from pricing
never estimates as `$0`.

---

## Shared machinery (provider-independent)

### 1. Prefix hits: `deriveChainHits`

The backend resolves a set of prior "prefix hits" — points in the conversation a
model already processed — keyed to positions (`depth`) in the current message
chain. From these we compute:

- **`deepest`**: the single hit at the greatest depth across *all* models. Used
  only to anchor the prompt-size estimate.
- **`perModel`**: the deepest hit *for each specific model*. Used to derive that
  model's own warm prefix. This is what keeps warm prefixes **isolated per
  provider** — a candidate never borrows another provider's cache.
- **`perModelBuckets`**: the deepest hit per model **per reasoning bucket**,
  consumed by `selectPrefixHit` for effort-keyed models (see §3). Legacy
  entries without a bucket live under `null`.

Entry freshness mirrors provider cache TTLs: stored entries go stale after
~5 minutes and are only served while fresh. A served turn refreshes an entry's
clock **only when the provider actually read cache** (`cache_read_tokens > 0`)
and only the entry in the serving reasoning bucket — a cross-effort turn must
not keep a partition alive that the provider never touched, and a cache miss
must not advertise warmth that provably was not there. Each completed turn also
writes a new, deeper entry in its own bucket, so an active conversation's
current partition never goes stale mid-use, while an abandoned partition (e.g.
after an effort switch) expires on the provider's schedule.

### 2. Prompt-size estimate: `est_prompt_tokens`

Starting point is the new tail (`newTailChars / 4`, `CHARS_PER_TOKEN = 4`). If
there's a `deepest` hit, we add its `prompt_tokens`:

- **Same tokenizer family** as the deepest hit's model → use its count directly.
- **Different tokenizer family** → scale by `CROSS_TOKENIZER_RATIO = 1.1`
  (a flat approximation; real cross-tokenizer ratios vary by content).

`tokenizerFamily` groups by provider, except Fireworks is split by model family
(e.g. `fireworks/deepseek`, `fireworks/glm`) because Fireworks serves models with
different tokenizers under one provider.

### 3. Warm prefix: gating a hit down to `warm_tokens`

Hit **selection** is reasoning-scope aware (`selectPrefixHit`). Live validation
showed most providers partition their prompt cache by the effective reasoning
payload, so each model carries a `reasoning_cache_scope`
(`model_runtime_overrides.ts`):

- `shared` (Fireworks; `gpt-4.1-mini`): the deepest hit for the model, any
  reasoning bucket.
- `effort_keyed` (OpenAI reasoning models, all Anthropic, and the default for
  unlisted models): the deepest hit **in the candidate's current reasoning
  bucket** — the resolved effective effort (omitted requests resolve to
  `medium` or the closest supported level; explicit off is the `"off"`
  bucket). Bucket partitions coexist (`A -> B -> A` reuses A's still-warm
  entry), so a deeper cross-bucket entry never shadows a valid same-bucket one.
  Entries written before buckets existed (`reasoning_bucket = null`) are a
  fallback only: a same-bucket entry always wins, and the legacy entry is used
  when no same-bucket entry exists, so a rollout never cools a genuinely warm
  prefix.

The selected hit then only counts as warm if it passes **three gates**:

| Gate | OpenAI / Fireworks | Anthropic |
| --- | --- | --- |
| **Fingerprint match** | `response_format` must match | `tool_choice` **and** `response_format` must match |
| **Lookback** | always in range | hit's block must be within `ANTHROPIC_LOOKBACK_BLOCKS = 19` of the incoming block count |
| **Minimum** | prompt ≥ provider minimum | prompt ≥ that Anthropic model's minimum |

If all pass, `warm_tokens` is the hit's `prompt_tokens` — **OpenAI rounds it down
to a 128-token boundary** via `openAiCachedPrefixTokens`; Anthropic/Fireworks use
the raw count.

### 4. The clamp

```ts
estPrompt = Math.max(estPrompt, warmTokens + newTokens);
```

A cross-tokenizer switch-back can make the global `deepest`-anchored estimate
*smaller* than a candidate's own provider-counted warm prefix. The tail after the
deepest hit is fresh for every provider, so we clamp the prompt estimate to never
fall below `warm + newTail`. This guarantees the fresh tail stays billable and
`warm_tokens ≤ est_prompt_tokens` always holds.

---

## Per-provider cost heuristics

Cache pricing is expressed relative to base input price. The concrete rates come
from the router catalog/pricing lookup (see [Pricing sources](#pricing-sources)),
not hard-coded here — but the **structural rules** below are provider-specific.

### OpenAI

- **Automatic caching, no write fee.** Cost = `cachedTokens × cacheRead +
  uncachedTokens × input + output`. There is no separate cache-write charge.
- **Minimum 1024 tokens** (`OPENAI_MIN_CACHE_TOKENS`). Prompts below this cache
  nothing.
- **128-token increments** (`OPENAI_CACHE_INCREMENT_TOKENS`). Cached prefixes
  round *down* to `1024, 1152, 1280, …`. `openAiCachedPrefixTokens(1300) = 1280`.
- Docs: <https://developers.openai.com/api/docs/guides/prompt-caching>.

### Anthropic

- **Explicit cache breakpoints with a write premium.** A cache *write* costs
  `cacheWrite` (the catalog carries the **5-minute** rate, ≈ `1.25×` input); a
  cache *read* costs `cacheRead` (≈ `0.1×` input).
- **Cache miss writes the whole prefix.** On a miss (no readable prefix), the
  entire prompt is billed at the write rate if it meets the model's minimum —
  because you're paying to populate the cache for next time.
- **No double-billing on a hit.** When any tokens are cached-read *or*
  cache-written, the uncached-input charge is zeroed
  (`uncachedInputTokens = cached>0 || write>0 ? 0 : input`). This mirrors the fix
  in `calculator.ts` — a full cache hit must not also pay standard input.
- **Per-model minimums** (`anthropicMinCacheTokens`), matching Anthropic's docs:

  | Model family | Min tokens |
  | --- | --- |
  | Opus 4.6 / 4.5, Haiku 4.5 | 4096 |
  | Opus 4.7, Haiku 3.5, Mythos preview | 2048 |
  | Sonnet (any), Opus 4.8, unknown fallback | 1024 |
  | Fable 5, Mythos 5 (non-preview) | 512 |

- **20-block lookback.** Anthropic checks ~20 positions before a breakpoint,
  counting the breakpoint itself — so an entry hits only if **≤ 19** blocks were
  appended after it (`ANTHROPIC_LOOKBACK_BLOCKS = 19`). Beyond that the prefix
  goes cold.
- **`tool_choice` sensitivity.** Flipping `tool_choice` busts Anthropic's message
  cache (but not automatic vendor caches), so Anthropic's warm gate checks both
  `tool_choice` and `response_format`.
- Docs: <https://platform.claude.com/docs/en/build-with-claude/prompt-caching>.

### Fireworks

- **Automatic caching, no write fee, no minimum, no rounding.**
  `providerMinCacheTokens = 0` and the cacheable prefix is `floor(prefix)` — even
  small prefixes warm. Cost = `cachedTokens × cacheRead + uncachedTokens ×
  input + output`.
- **Cached read is a per-model discount** carried in pricing (e.g. GLM 5.2 =
  `$0.14/MTok` cached vs `$1.40` input). See the pricing override note below.
- **Cache hits depend on session affinity.** Real Fireworks hits ride on
  session-affinity headers (`sendSessionAffinityHeaders`, set in `pi.ts`), not on
  anything in this file — but that's why warm Fireworks estimates are realistic.
- Docs: <https://docs.fireworks.ai/serverless/pricing>.

---

## Single-turn estimate: `est_input_cost_usd`

```
remainder = max(0, estPrompt − warmTokens)
rate      = (Anthropic and estPrompt ≥ min) ? cacheWrite : input
cost      = (warmTokens × cacheRead + remainder × rate) / 1e6
```

Only the input side. `warm_tokens` reads at `cacheRead`; the remainder writes (for
a cacheable Anthropic prompt) or pays standard input (everyone else).

---

## Fixed-turn projection: `fixed_turn_cost_estimate`

Answers: *"if I pin this model and run a `FIXED_TURN_COST_PROJECTED_TURNS = 10`
turn agent loop from here, what does it cost (input + output)?"* Config lives in
[`fixed_turn_cost_config.ts`](./fixed_turn_cost_config.ts).

**Output tokens per turn** are bucketed by the resolved reasoning effort:

| effort | off | minimal | low | medium | high | xhigh |
| --- | --- | --- | --- | --- | --- | --- |
| tokens | 1200 | 1400 | 1800 | 2500 | 4000 | 6500 |

**Per-turn cache-hit probability** blends the hit and miss cost of each projected
turn:

| provider | openai | anthropic | fireworks |
| --- | --- | --- | --- |
| p(hit) | 0.95 | 0.99 | 0.88 |

**The loop** (per turn `t`, `out` = the bucket above):

- `inputTokens = estPrompt + (t − 1) × out` — each turn folds the previous
  turn's output into the next request.
- **Turn 1** is deterministic: cached tokens = the measured `warmTokens`, treated
  as a certain hit if `warm > 0`.
- **Turns 2..10**: the reusable prefix is `estPrompt + (t − 2) × out`. The
  `(t − 2)` (not `t − 1`) is important — **the immediately previous output was in
  *this* request, not a prior one, so it is not yet cacheable**. From that prefix
  we compute `cacheableTokens` per the provider rules, then take
  `hitCost × p + missCost × (1 − p)`.

`deterministicTurnCost` applies the per-provider cost model above (including the
Anthropic write-on-miss and no-double-bill rules), clamping `cached ≤ input`.

Returns `null` for providers with no cache model (`fixedTurnCacheProvider`), and
the whole field is `null` when pricing is unknown.

---

## Formulas

**Notation.** All prices are per-million-token rates, so every cost is divided by
$M = 10^6$. For a candidate: base input $r_\text{in}$, cached read $r_\text{cr}$,
cache write $r_\text{cw}$, output $r_\text{out}$; estimated prompt $p =
\texttt{est\_prompt\_tokens}$, warm prefix $w = \texttt{warm\_tokens}$, new tail
$n$, and per-turn output bucket $o$ (from the reasoning effort).

### OpenAI cached-prefix rounding

$$
\operatorname{cachedPrefix}(x) =
\begin{cases}
0 & x < 1024 \\[2pt]
1024 + 128\left\lfloor \dfrac{x - 1024}{128} \right\rfloor & x \ge 1024
\end{cases}
$$

### Cacheable prefix of $\rho$ tokens, by provider

$$
\operatorname{cacheable}(\rho) =
\begin{cases}
\operatorname{cachedPrefix}(\rho) & \text{OpenAI} \\[2pt]
\lfloor \rho \rfloor \;\text{if}\; \rho \ge \operatorname{min}(model),\; \text{else } 0 & \text{Anthropic} \\[2pt]
\lfloor \rho \rfloor & \text{Fireworks}
\end{cases}
$$

### Single-turn input cost — `est_input_cost_usd`

With remainder rate $r_\text{rem} = r_\text{cw}$ when the model is Anthropic and
$p \ge \operatorname{min}(model)$, otherwise $r_\text{rem} = r_\text{in}$:

$$
\texttt{est\_input} = \frac{w \cdot r_\text{cr} + \max(0,\; p - w)\cdot r_\text{rem}}{M}
$$

### One projected turn — `deterministicTurnCost`

Given request input $I$, cached tokens $c$ (clamped to $0 \le c \le I$), output
$o$. **OpenAI / Fireworks** (no write fee):

$$
C(I, c, o) = \frac{c\cdot r_\text{cr} + (I - c)\cdot r_\text{in} + o\cdot r_\text{out}}{M}
$$

**Anthropic** — write tokens $k$ and uncached tokens $u$ capture "a miss writes
the whole prefix" and "a hit/​write is never also billed as standard input":

$$
k =
\begin{cases}
I - c & \text{hit and } c > 0 \\
I & \text{no hit and } I \ge \operatorname{min}(model) \\
0 & \text{otherwise}
\end{cases}
\qquad
u = \begin{cases} 0 & c > 0 \text{ or } k > 0 \\ I & \text{otherwise} \end{cases}
$$

$$
C_A(I, c, o) = \frac{c\cdot r_\text{cr} + k\cdot r_\text{cw} + u\cdot r_\text{in} + o\cdot r_\text{out}}{M}
$$

### Fixed-turn total — `fixed_turn_cost_estimate.total_cost_usd`

Per turn $t$, request input and reusable prefix are

$$
I_t = p + (t-1)\,o, \qquad \rho_t = p + (t-2)\,o, \qquad c_t = \operatorname{cacheable}(\rho_t).
$$

The $(t-2)$ — not $(t-1)$ — encodes that the previous turn's output is in *this*
request and was not yet in a prior request's input, so it isn't cacheable yet.
With per-provider hit probability $\pi$:

$$
\texttt{total} =
\underbrace{C(I_1, w, o)}_{\text{turn 1: measured warm}}
\;+\;
\sum_{t=2}^{10}
\begin{cases}
C(I_t, 0, o) & c_t = 0 \\[4pt]
\pi\,C(I_t, c_t, o) + (1-\pi)\,C(I_t, 0, o) & c_t > 0
\end{cases}
$$

(Turn 1 uses $C_A$ for Anthropic; the sum uses $C_A$ likewise.)

### Reasoning effort and caching

Changing reasoning effort changes both the projected cache amounts **and**, on
most models, the provider's cache identity. Live validation (decisive
anchor-warm/first-ever-cross probes plus router-path E2E):

- Investigations: [`../investigations/reasoning-cache-2026-07-06/`](../investigations/reasoning-cache-2026-07-06/),
  [`../investigations/provider-cache-confirmation-2026-07-07-rerun/`](../investigations/provider-cache-confirmation-2026-07-07-rerun/)
  (provider-direct, replicated), and
  [`../investigations/router-path-cache-validation-2026-07-07/`](../investigations/router-path-cache-validation-2026-07-07/)
  (through the real router/Pi path).

Validated behavior, encoded as `reasoning_cache_scope` in
`model_runtime_overrides.ts`:

- **`effort_keyed`** — each effective reasoning effort warms its own provider
  cache partition. A first-ever effort **misses** a steady-warm prefix (OpenAI)
  or **re-writes** the cache (Anthropic), and switching back reuses that
  effort's still-warm partition (partitions coexist). Applies to all OpenAI
  reasoning models (`gpt-5.5`, `gpt-5.4-mini/nano`, `o3`, `o4-mini`) and all
  Anthropic models. Haiku is effort-keyed **because pi-ai places
  `cache_control` on message blocks**, which Anthropic invalidates on thinking
  changes; under a system-block breakpoint its budget-thinking cache would be
  shared — revalidate if pi-ai's Anthropic cache placement changes.
- **`shared`** — one partition regardless of effort (Fireworks DeepSeek
  Pro/Flash, GLM 5.2).

Reasoning resolution (`reasoning.ts`) feeding the buckets:

- **Omitted** requests default to `medium` (or the closest supported level:
  `medium → low → high → minimal → xhigh`) for every reasoning-capable model —
  never to `off`. Live probes showed "send nothing" is provider-specific
  (quiet on some models, default reasoning on others, and a hard provider 400
  on o-series, where pi-ai injects effort `none` that they reject), so Dari
  always resolves an explicit level. Only non-reasoning models (`gpt-4.1-mini`)
  omit the field.
- **Explicit `off`** is honored only by models with a true non-reasoning mode
  (o3/o4-mini advertise none and are filtered for off requests). The wire form
  is one per model: field omission where omission is genuinely quiet, or
  provider-literal `reasoning_effort: "none"` injected at the payload boundary
  for Fireworks DeepSeek, which otherwise keeps thinking when the field is
  absent.

How the estimator uses it:

- Prefix entries record the serving request's **resolved** reasoning bucket
  (`effectiveReasoningForModel` output; `"off"` for explicit-off payloads),
  threaded runtime → ingest → `routing_prefix_entries.reasoning_bucket` →
  resolve → `selectPrefixHit`. Because omitted resolves to an explicit level,
  omitted traffic lands in that level's bucket (usually `medium`).
- For `effort_keyed` candidates, `warm_tokens`/`est_input_cost_usd` and the
  fixed-turn turn-1 seed come from the **same-bucket** hit only; a cross-effort
  turn is priced as a full miss/write, and a switch-back is priced warm again.
  Legacy entries without a bucket are a fallback when no same-bucket entry
  exists (rollout default-open).
- Each model has exactly one wire form per bucket, so buckets map 1:1 to
  distinct provider payloads.
- The projected turns 2..10 use the per-turn bucket $o$ as before: higher effort
  grows the folded-output prefix faster ⇒ larger
  $c_t = \operatorname{cacheable}(\rho_t)$ and a larger fresh remainder
  $I_t - c_t$.
- Effort is resolved **per candidate** (`reasoningEffortByModel`), so two
  candidates in the same request can use different buckets (e.g. one model's
  closest-to-medium fallback differs from another's), producing different
  `assumed_reasoning_effort` and cache math side by side.

---

## Edge cases

| Case | Behavior |
| --- | --- |
| **Prompt < 1024 (OpenAI)** | No cache. `warm = 0`, cold; cacheable stays 0 until the folded output pushes the prefix over 1024. |
| **128-boundary (OpenAI)** | `openAiCachedPrefixTokens` floors to `1024 + 128k` (e.g. 2500 → 2432). |
| **Super-long prompt (100k+)** | Finite; a cold candidate pays full input (Anthropic pays full cache-write). |
| **Cross-tokenizer switch-back** | The clamp keeps `est_prompt ≥ warm + newTail`, so a candidate's own warm prefix is never under-counted by another provider's shallower deepest hit. |
| **Anthropic lookback expiry** | Hit whose block is > 19 back → `warm = 0`, cold, pays full write. Models the 20-block window closing during long / switch-heavy conversations. |
| **Reasoning effort change (effort-keyed model)** | Prefix warmed under `off` is cold for `high` → full miss/write price. Switch-back (`A -> B -> A`) reuses A's same-bucket entry → warm again. Legacy bucketless entries stay warm for any effort. |
| **`tool_choice` / `response_format` change** | Busts Anthropic's warm prefix only; OpenAI/Fireworks keep their automatic-cache warmth (they only check `response_format`). |
| **Never-used candidate** | No `perModel` hit → cold; prompt anchored on the cross-tokenizer deepest estimate. |
| **Fireworks tiny prefix** | Warms anyway (no minimum). |
| **Unknown pricing** | `est_input_cost_usd = null`, `fixed_turn_cost_estimate = null`, `pricing_known = false`. |
| **Reasoning-required model** | If it can't do `off`, effort resolves to a default (e.g. `medium`) → the 2500-token output bucket. |

---

## Pricing sources {#pricing-sources}

`PricingLookup` resolves each model's `{input, output, cacheRead, cacheWrite}`
from resolved router catalog `model_prices`. The catalog stores provider
cached-input/cache-write rates directly; when a cached rate is `null`, cached
prompt buckets bill at the normal input rate rather than `$0`. A model missing
from resolved catalog prices returns `null` (never `$0`).

---

## What this deliberately does *not* model

Because estimates cover models the router hasn't executed, the following are
intentional simplifications, not bugs:

- **Flat `1.1×` cross-tokenizer ratio** — real ratios vary by content/language.
- **Turn-1 warm prefix is a certain hit** — a measured hit may have gone stale
  (e.g. Anthropic's 5-min TTL) but is treated as warm.
- **The fixed-turn projection assumes you pin one model for all 10 turns** — it
  does not model further switching inside the window, folds only `output` as
  per-turn growth (not new user input), and does not re-apply Anthropic's 20-block
  lookback to the *future* projected turns (only the current turn's single-turn
  estimate applies it).
- **Constant per-provider hit probabilities** — a coarse stand-in for real cache
  behavior.

These bias absolute numbers but largely cancel in *relative* candidate ranking,
which is what the selector needs.

---

## Tests

- [`cost.test.ts`](./cost.test.ts) — unit coverage of the heuristics, boundaries,
  and every edge case above.
- [`server.test.ts`](./server.test.ts) / [`routing.test.ts`](./routing.test.ts) —
  integration: the estimates reach the selector prompt.
- Keep parity with `cache-graphing/.../calculator.ts` and `pricing.ts` when
  editing any minimum, multiplier, or hit probability.
