# Findings — Provider Cache Confirmation (2026-07-07)

Independent, provider-direct re-validation of whether changing the
reasoning/thinking configuration creates a separate provider cache identity.

**Headline:** For the reasoning-capable models, **changing reasoning effort
does bust the prompt cache** on OpenAI (all reasoning models) and on Anthropic
**adaptive**-thinking models (Opus 4.8, Sonnet 4.6). It does **not** bust the
cache on Anthropic **budget**-thinking Haiku 4.5 or on Fireworks. This
**confirms and sharpens** the prior `reasoning-cache-2026-07-06` investigation,
and it **contradicts the naive prior** (mine included) that reasoning effort is
never part of the cache key.

> Honesty note: I began expecting "shared" for OpenAI (its docs key caching on
> input-prefix content, and reasoning_effort is not prefix content). The
> **decisive isolation test refuted that** — see method below. The earlier
> investigation was right.

## Method that made it decisive

The interleaved matrix (`same-X`, `alt-omitted-X`, `alt-low-high`, triad) shows
the pattern but cannot separate *shared cache* from *each effort reads its own
prior write*, because every variant recurs. The clean separator
(`scripts/decisive.py`): **warm one anchor variant to steady state, then send a
never-before-used cross variant on the same key/prefix.**

- Cross **reads** the anchor-warmed prefix ⇒ **shared**.
- Cross **misses / re-writes** while the anchor keeps reading ⇒ **effort-keyed**.

OpenAI's write→read propagation delay (first repeat often misses) is controlled
by warming the anchor 4–8× first, so a cross miss cannot be blamed on propagation.

## Provider-by-provider summary

| Provider | Cache-key transport (confirmed) | Reasoning → cache identity |
| --- | --- | --- |
| OpenAI | `prompt_cache_key` (Responses API) | **Effort-keyed.** Every reasoning model: a first-ever effort misses a fully-warmed prefix, then warms its own. |
| Anthropic | `cache_control:{ephemeral}` on the **system** block (Messages API) | **Split by thinking mode.** Adaptive (Opus/Sonnet) = effort-keyed (cross-effort **re-writes**). Budget (Haiku) = shared (cross-effort **reads**). Off-ish (omitted/off) share. |
| Fireworks | `session_id` / `x-session-affinity` / `x-client-request-id` headers | **Shared** across efforts. DeepSeek clean; GLM shares but has flaky warmup. |

## Model-by-model verdict

| Router model | Supported reasoning (live) | Rejected (live) | Cache identity | Confidence |
| --- | --- | --- | --- | --- |
| `openai/gpt-5.5-pro` | omitted, medium, high, xhigh | — (low/none/minimal not tested) | **No observable cache telemetry** (`cached_tokens=0` on every call incl. same-mode). Do not assume warmth. | decisive-null |
| `openai/gpt-5.5` | omitted, none, low, medium, high, xhigh | minimal | **effort_keyed** | decisive |
| `openai/gpt-4.1-mini` | omitted only | low (400) | non-reasoning; only one mode → N/A (trivially shared) | strong |
| `openai/o3` | omitted, low, medium, high | none, minimal | **effort_keyed** | matrix + family |
| `openai/o4-mini` | omitted, low, medium, high | none, minimal | **effort_keyed** | decisive |
| `openai/gpt-5.4-mini` | omitted, none, low, medium, high, xhigh | minimal | **effort_keyed** | matrix + family |
| `openai/gpt-5.4-nano` | omitted, none, low, medium, high, xhigh | minimal | **effort_keyed** | decisive |
| `anthropic/claude-opus-4-8` | omitted, off, low, medium, high, xhigh | — | **effort_keyed** (adaptive); off-ish share | decisive |
| `anthropic/claude-sonnet-4-6` | omitted, off, low, medium, high | — | **effort_keyed** (adaptive); off-ish share | decisive |
| `anthropic/claude-haiku-4-5` | omitted, off, low, medium, high | — | **shared** (budget); off & non-off all read | decisive |
| `fireworks/deepseek-ai/DeepSeek-V4-Pro` | omitted, none, low, medium, high | minimal | **shared** | matrix (first-ever cross reads full) |
| `fireworks/deepseek-ai/DeepSeek-V4-Flash` | omitted, none, low, medium, high | minimal | **shared** | matrix |
| `fireworks/zai-org/GLM-5.2` | omitted, none, low, medium, high, **max** | minimal | **shared** (flaky warmup) | decisive (settle test) |
| `fireworks/nvidia/Nemotron-120B-A12B` | — | all (404 NOT_FOUND) | **unavailable** | confirmed |

## Representative raw rows

Decisive isolation (`results/decisive-2026-07-07T06-12-33.jsonl`), anchor warmed
×4 then first-ever `high`:

```
openai/gpt-5.4-nano  omitted->high : anchor rd 0,5888,5888,5888 | HIGH rd0(MISS) | omitted rd5888 | HIGH rd5888
openai/gpt-5.4-nano  low->high     : anchor rd 0,5888,5888,0    | HIGH rd0(MISS) | low rd5888     | HIGH rd5888
openai/o4-mini       omitted->high : anchor rd 0,6528,6528,6528 | HIGH rd0(MISS) | omitted rd6528 | HIGH rd6528
openai/gpt-5.5       omitted->high : anchor rd 0,6400,0,6400    | HIGH rd0(MISS) | omitted rd6400 | HIGH rd6400
anthropic/opus-4-8   low->high     : anchor rd 0/wr12280,rd12280...| HIGH rd0/WR12280(REWRITE) | low rd12280 | HIGH rd12280
anthropic/sonnet-4-6 low->high     : anchor rd 0/wr7346,rd7346... | HIGH rd0/WR7346(REWRITE)  | low rd7346  | HIGH rd7346
anthropic/haiku-4-5  low->high     : anchor rd 0/wr7341,rd7341... | HIGH rd7341(READ=SHARED)  | low rd7341  | HIGH rd7341
fireworks/glm-5.2    omitted->high : anchor rd 0,6947,6947,6947 | HIGH rd8(flaky) | omitted rd6947 | HIGH rd6947
```

GLM settle (`results/glm-settle-*.jsonl`), omitted warmed ×8 then first-ever
low/high/medium on the same key: `low rd8 (flaky), high rd6949 (READ), medium
rd6949 (READ)` ⇒ **shared** (the single `rd8` was warmup flakiness, not effort
partitioning — two other first-ever efforts read the full cache).

DeepSeek matrix (`results/provcache-*-fireworks.jsonl`),
`alt-omitted-low`: first-ever `low` at step 2 = `rd6675` (reads omitted's
one-call-old write) ⇒ **shared**.

Nemotron (`results/nemotron-confirm.jsonl`): HTTP 404
`Model not found, inaccessible, and/or not deployed`.

## Differences vs the prior investigation (`reasoning-cache-2026-07-06`)

- **Confirms** `gpt-5.4-mini/nano` effort-sensitivity (I doubted it a-priori; the
  decisive test proved it).
- **Sharpens** `o3` / `o4-mini` / `gpt-5.5` from the prior's soft "treat
  conservatively" to a clear **effort_keyed** verdict (decisive on o4-mini and
  gpt-5.5).
- **Confirms** Anthropic adaptive Opus/Sonnet = effort-keyed and Haiku = shared,
  and gives the crisp mechanism: adaptive `output_config.effort` re-writes the
  system cache; budget `thinking` reuses it (consistent with Anthropic docs that
  say thinking-param changes reuse cached **system** prompts but invalidate
  **message** breakpoints).
- **Confirms** Fireworks shared and Nemotron unavailable.
- **New:** GLM 5.2 accepts `max`; GLM warmup is flaky (occasional 8-token
  partial reads) but not effort-partitioned.
- **Corrects a naive prior:** "reasoning effort is not part of the prompt-cache
  key" is empirically **false** for OpenAI reasoning models and Anthropic
  adaptive models.

## Cache-key transport confirmed

All three transports produced cache reads exactly as Dari/Pi intends:
OpenAI `prompt_cache_key` (best-effort, effort-keyed), Anthropic system-block
`cache_control` (crisp write/read counters), Fireworks session-affinity headers
(reads returned via `prompt_tokens_details.cached_tokens`).

## Was router/Pi-path validation necessary?

Not to answer the cache-identity question — provider-direct evidence is clear,
consistent, and uses the same transports Dari/Pi sends. **One Dari-specific
dependency remains:** the Anthropic verdict is mode-specific (adaptive vs
budget). The estimator's Anthropic scoping should follow **whichever thinking
payload Pi actually emits per model**. A light router/Pi-path check of Pi's
Anthropic thinking shape (adaptive `output_config.effort` vs
`thinking.budget_tokens`) and of `conversationId` stability would close that gap;
it is optional for the cache-scope classification itself.

## Estimator / cache-graph implications

The current `cost.ts` warm-prefix gate keys only on `tool_choice` (Anthropic)
and `response_format` — **not** on reasoning effort. Given these results, it
**over-estimates warm reuse when reasoning effort changes between turns** for
OpenAI reasoning models and Anthropic adaptive models. (This also means my own
`cost.md` note — "reasoning effort is not a cache-busting fingerprint … accurate
for OpenAI/Fireworks and close for Anthropic" — is wrong for those models and
should be corrected.)

Scope of impact: mainly the single-turn `est_input_cost_usd` warm detection and
the **turn-1 warm seed** of the fixed-turn projection (within one fixed-turn
projection the effort is constant across the 10 pinned turns, so the projected
cache math is internally consistent; the error is at the decision point when a
prior turn used a different effort).

### Recommended code changes

1. **Add per-model metadata** `reasoning_cache_scope`:
   - `effort_keyed`: `openai/gpt-5.5`, `openai/gpt-5.4-mini`, `openai/gpt-5.4-nano`,
     `openai/o3`, `openai/o4-mini`, `anthropic/claude-opus-4-8`,
     `anthropic/claude-sonnet-4-6`.
   - `shared`: `anthropic/claude-haiku-4-5`,
     `fireworks/deepseek-ai/DeepSeek-V4-Pro`,
     `fireworks/deepseek-ai/DeepSeek-V4-Flash`, `fireworks/zai-org/GLM-5.2`.
   - `none_observed`: `openai/gpt-5.5-pro` (treat prefix as cold/uncertain).
   - `n/a`: `openai/gpt-4.1-mini` (single mode).
2. **Warm-prefix gate + prefix-hit fingerprint:** when
   `reasoning_cache_scope == effort_keyed`, include the **effective reasoning
   effort** in the fingerprint, grouping off-ish variants (`omitted`/`off`/`none`)
   into one bucket (they share). Do not fingerprint reasoning for `shared`.
3. **Prefer telemetry over heuristic:** when observed provider
   `cached_tokens`/`cache_read_input_tokens` exist for a prior turn, use them
   instead of the reasoning-scope heuristic.
4. **Catalog/metadata corrections** (variant support):
   - Remove `minimal` from `gpt-5.4-mini`, `gpt-5.4-nano`, `o3`, `o4-mini`, and
     the Fireworks DeepSeek/GLM exposed levels.
   - Do not advertise `none`/`minimal` for `o3`/`o4-mini` (both rejected;
     omission still works).
   - `gpt-4.1-mini` should not expose any explicit reasoning level (rejects `low`).
   - Add `max` to `fireworks/zai-org/GLM-5.2` supported levels.
   - Remove `fireworks/nvidia/Nemotron-120B-A12B` from the catalog (404).
5. **cache-graph parity:** if the estimator starts reasoning-scoping warm
   prefixes, mirror the same scope rule in `cache-graphing` so the two stay in
   sync.

## Open / residual questions

- Does OpenAI `omitted` share a cache with an explicit level equal to the model
  default (e.g. `omitted` vs `medium`)? Not tested; treat distinct values as
  distinct unless proven otherwise.
- `gpt-5.5-pro`: whether caching exists but is simply not surfaced in usage, or
  is genuinely absent. Either way, do not assume warmth.
- Confirm Pi's exact Anthropic thinking payload per model to pick the right
  scope (adaptive → effort_keyed, budget → shared).
