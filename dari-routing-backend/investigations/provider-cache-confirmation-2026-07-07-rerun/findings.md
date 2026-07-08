# Findings — Provider Cache Confirmation Rerun (2026-07-07)

Full re-execution with fresh run IDs, fresh isolation keys, and ~580 new
provider calls. All conclusions below are derived from **this rerun's raw data**
(`results/*.jsonl`); comparisons reference the two prior investigations.

**Headline (replicated):** changing reasoning effort **creates a separate
provider cache identity** on every OpenAI reasoning model tested and on
Anthropic **adaptive**-thinking models (Opus 4.8, Sonnet 4.6). It does **not**
on Anthropic **budget**-thinking Haiku 4.5 or on Fireworks (DeepSeek, GLM).
Off-ish variants (omitted / off / none) share with each other everywhere they
were tested.

## Why the decisive test settles it

The interleaved matrix cannot distinguish "shared cache" from "each effort reads
its own prior write", and OpenAI's write→read propagation delay makes any
single post-warm call ambiguous. `scripts/decisive.py` removes both confounds:
warm ONE anchor variant to steady state (3–4 consecutive full reads), then send
a **never-before-used** cross variant on the same key and prefix.

- Cross **reads** ⇒ shared. Cross **misses/re-writes** while the anchor still
  reads ⇒ effort-keyed. Propagation cannot explain a miss on a prefix that is
  demonstrably readable in the immediately surrounding calls.

## Provider-by-provider

| Provider | Transport (confirmed live) | Verdict |
| --- | --- | --- |
| OpenAI | Responses API + `prompt_cache_key`; telemetry `input_tokens_details.cached_tokens` | **Effort-keyed** for all reasoning models. First-ever cross effort always missed a steady-warm prefix (6/6 decisive triples), then hit once its own partition warmed. Off-ish variants share. Best-effort noise exists but is orthogonal (occasional same-mode misses). |
| Anthropic | Messages API + `cache_control:{ephemeral}` on system block; telemetry `cache_creation` / `cache_read_input_tokens` | **Split by thinking mode.** Adaptive (`thinking.type=adaptive` + `output_config.effort`, Opus/Sonnet): first-ever cross effort **re-writes** (`rd=0/wr=full`) → effort-keyed. Budget (`thinking.type=enabled`+`budget_tokens`, Haiku): first-ever cross effort **reads** → shared. `omitted` ↔ `off` share on all three. |
| Fireworks | Chat Completions + `session_id`/`x-session-affinity`/`x-client-request-id`; telemetry `prompt_tokens_details.cached_tokens` | **Shared** across efforts. DeepSeek Pro decisive: first-ever `high` read the full omitted-warmed prefix. GLM settle: first-ever `high`/`medium`/`max` all read full; only the *first payload-change request* on a session flakes (`rd=8`), regardless of which effort it is. |

## Model-by-model verdicts (this rerun's data)

| Router model | Live-supported variants | Live-rejected | Cache identity | Evidence grade |
| --- | --- | --- | --- | --- |
| `openai/gpt-5.5-pro` | omitted, medium, high, xhigh | — | **none_observed** — `cached_tokens=0` on all 13 calls incl. same-mode repeats; do not assume warmth | decisive-null |
| `openai/gpt-5.5` | omitted, none, low, medium, high, xhigh | minimal | **effort_keyed** | decisive |
| `openai/gpt-4.1-mini` | omitted | low | n/a (non-reasoning, single mode); same-mode hits | strong |
| `openai/o3` | omitted, low, medium, high | none, minimal | **effort_keyed** | decisive (upgraded from matrix+family) |
| `openai/o4-mini` | omitted, low, medium, high | none, minimal | **effort_keyed** | decisive |
| `openai/gpt-5.4-mini` | omitted, none, low, medium, high, xhigh | minimal | **effort_keyed** | decisive (upgraded) |
| `openai/gpt-5.4-nano` | omitted, none, low, medium, high, xhigh | minimal | **effort_keyed** (vs omitted AND vs low) | decisive |
| `anthropic/claude-opus-4-8` | omitted, off, low, medium, high, xhigh | — | **effort_keyed** (adaptive); off-ish share | decisive ×2 anchors |
| `anthropic/claude-sonnet-4-6` | omitted, off, low, medium, high | — | **effort_keyed** (adaptive); off-ish share | decisive |
| `anthropic/claude-haiku-4-5` | omitted, off, low, medium, high | — | **shared** (budget) | decisive ×2 anchors |
| `fireworks/deepseek-ai/DeepSeek-V4-Pro` | omitted, none, low, medium, high | minimal | **shared** | decisive (upgraded) |
| `fireworks/deepseek-ai/DeepSeek-V4-Flash` | omitted, none, low, medium, high | minimal | **shared** | matrix (first-ever cross reads full one call after warm) |
| `fireworks/zai-org/GLM-5.2` | omitted, none, low, medium, high, **max** | minimal | **shared**, flaky first payload-change request | decisive (settle, 4 first-ever crosses) |
| `fireworks/nvidia/Nemotron-120B-A12B` | — | all | **unavailable** (HTTP 404 `Model not found, inaccessible, and/or not deployed`) | confirmed |

## Representative raw rows

Decisive isolation (`results/decisive-2026-07-07T07-01-27.jsonl`), anchor
warmed ×4 then first-ever `high` on the same key:

```
openai/gpt-5.4-nano  omitted→high : anchor rd 0,5888,5888,5888 | HIGH rd0 MISS | omitted rd5888 | HIGH rd5888
openai/gpt-5.4-nano  low→high     : anchor rd 0,5888,5888,5888 | HIGH rd0 MISS | low rd5888     | HIGH rd5888
openai/o3            omitted→high : anchor rd 0,6528,6528,6528 | HIGH rd0 MISS | omitted rd6528 | HIGH rd6528
openai/o4-mini       omitted→high : anchor rd 0,6528,6528,6528 | HIGH rd0 MISS | omitted rd6528 | HIGH rd6528
openai/gpt-5.5       omitted→high : anchor rd 0,6400,0,6400    | HIGH rd0 MISS | omitted rd6400 | HIGH rd6400
openai/gpt-5.4-mini  omitted→high : anchor rd 0,6400,6400,6400 | HIGH rd0 MISS | omitted rd6400 | HIGH rd0†
anthropic/opus-4-8   low→high     : anchor wr12281,rd12281×3   | HIGH rd0/WR12281 REWRITE | low rd12281 | HIGH rd12281
anthropic/opus-4-8   omitted→high : anchor wr12278,rd12278×3   | HIGH rd0/WR12278 REWRITE | omitted rd12278 | HIGH rd12278
anthropic/sonnet-4-6 low→high     : anchor wr7341,rd7341×3     | HIGH rd0/WR7341 REWRITE  | low rd7341  | HIGH rd7341
anthropic/haiku-4-5  low→high     : anchor wr7342,rd7342×3     | HIGH rd7342 READ=SHARED  | low rd7342  | HIGH rd7342
anthropic/haiku-4-5  omitted→high : anchor wr7340,rd7340×3     | HIGH rd7340 READ=SHARED  | omitted rd7340 | HIGH rd7340
fireworks/dsv4-pro   omitted→high : anchor rd 0,6679,6679,6679 | HIGH rd6679 READ=SHARED  | omitted rd6679 | HIGH rd6679
fireworks/glm-5.2    omitted→high : anchor rd 0,6952,6952,6952 | HIGH rd8 (flaky) | omitted rd6952 | HIGH rd6952
```

† gpt-5.4-mini step 7 (`high` 2nd call) also missed — consistent with OpenAI
write→read propagation on the high-partition's own first write; the decisive
signal is step 5's miss on the steady-warm omitted partition.

GLM settle (`results/glm-settle-2026-07-07T07-13-44.jsonl`): omitted warmed ×8
(`rd=6948` ×7), then first-ever `low rd=8` (flaky), `high rd=6948`,
`medium rd=6948`, `max rd=6948`. Three of four never-before-used efforts read the
omitted-warmed cache in full ⇒ shared; the single `rd=8` attaches to the first
payload-change request, not to a specific effort (matrix `alt-omitted-high` step
2 also flaked `rd=8` for `high`).

Matrix files: `results/provcache-2026-07-07T06-38-07-{openai,anthropic,fireworks}-rerun.jsonl`
(401 calls; per-sequence traces in `results/analysis-summary.json`).

## Anomalies observed (documented, non-blocking)

- `openai/o3` matrix `same-omitted` step 1 read `rd=6528` on a **first** call of
  an isolated sequence — a single cross-key/cross-prefix hit out of 183 OpenAI
  rerun calls. Cannot be explained by our isolation scheme (isolation key is the
  first prefix line); most plausibly an OpenAI-side block-reuse or telemetry
  quirk. Recorded; does not affect verdicts (all verdicts rest on replicated
  patterns and decisive triples).
- OpenAI best-effort misses: occasional same-mode `rd=0` (gpt-5.5 step 3 of its
  decisive warm; o3 matrix). Consistent with documented best-effort caching.
- GLM: first payload-change request on a session often reads only `rd=8`.

## Comparison with prior investigations

vs `reasoning-cache-2026-07-06` (original):
- **Confirms** every verdict-grade classification: gpt-5.4-mini/nano
  effort-sensitivity, o3/o4-mini caching with rejected `none`/`minimal`,
  Anthropic adaptive vs budget split, Fireworks shared, Nemotron 404,
  gpt-5.5-pro no-telemetry.
- **Sharpens** o3/o4-mini/gpt-5.5 from "treat conservatively" to decisive
  **effort_keyed**; sharpens Haiku from "shared more than adaptive" to decisive
  **shared**.

vs `provider-cache-confirmation-2026-07-07` (first confirmation pass):
- Identical verdicts on every model; this rerun upgrades o3, gpt-5.4-mini, and
  DeepSeek-Pro to decisive-grade, and adds `max` to the GLM settle crosses.
- New nuance: the GLM `rd=8` flake is positional (first payload-change request),
  not effort-specific.

## Was router/Pi-path validation necessary?

No for the cache-identity question: provider-direct evidence is unambiguous,
replicated across two independent runs, and uses the same transports Dari/Pi
sends (`prompt_cache_key` ← Pi sessionId; system-block `cache_control`;
Fireworks session-affinity headers). One targeted follow-up remains useful but
optional: confirm which Anthropic thinking payload Pi emits per model
(adaptive → effort_keyed scope, budget → shared scope), since the Anthropic
verdict is mode-specific.

## Estimator / cache-graph implications

`cost.ts`'s warm-prefix gate fingerprints only `tool_choice` (Anthropic) and
`response_format` — not reasoning. Given these replicated results it
**over-estimates warm reuse whenever reasoning effort changes between turns**
for OpenAI reasoning models and Anthropic adaptive models. `cost.md`'s current
claim that reasoning effort is not a cache-busting fingerprint is **wrong for
those models** and should be corrected.

Recommended code changes (same as first pass, now double-confirmed):

1. Add per-model metadata `reasoning_cache_scope`:
   - `effort_keyed`: `openai/gpt-5.5`, `openai/gpt-5.4-mini`,
     `openai/gpt-5.4-nano`, `openai/o3`, `openai/o4-mini`,
     `anthropic/claude-opus-4-8`, `anthropic/claude-sonnet-4-6`.
   - `shared`: `anthropic/claude-haiku-4-5`, `fireworks/deepseek-ai/DeepSeek-V4-Pro`,
     `fireworks/deepseek-ai/DeepSeek-V4-Flash`, `fireworks/zai-org/GLM-5.2`.
   - `none_observed`: `openai/gpt-5.5-pro` (treat as cold).
   - `n/a`: `openai/gpt-4.1-mini`.
2. When `effort_keyed`, include the **effective reasoning effort** in the
   prefix-hit fingerprint / warm gate, grouping off-ish (`omitted`/`off`/`none`)
   as one bucket.
3. Prefer observed provider cache telemetry over the heuristic when available.
4. Catalog corrections: drop `minimal` (gpt-5.4-mini/nano, o3, o4-mini,
   Fireworks DeepSeek/GLM); drop `none` for o3/o4-mini; no explicit levels for
   gpt-4.1-mini; add `max` to GLM 5.2; remove Nemotron.
5. Mirror any estimator reasoning-scope rule in `cache-graphing` to keep parity.

## Residual questions

- OpenAI `omitted` vs an explicit level equal to the model default: untested;
  treat distinct payloads as distinct partitions until proven otherwise.
- `gpt-5.5-pro`: caching may exist without usage telemetry; either way, treat as
  cold for estimates.
- The single o3 first-call `rd=6528` anomaly (above).
