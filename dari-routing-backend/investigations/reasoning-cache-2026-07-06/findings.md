# Findings

Live-provider runs on 2026-07-06 / 2026-07-07 tested whether otherwise
identical prompts reuse provider cache when the reasoning configuration changes.

## Verdict Summary

| Router model | Run coverage | Live-supported reasoning signals from probe | Cache identity verdict |
| --- | --- | --- | --- |
| `openai/gpt-5.5-pro` | 40 calls, core matrix | omitted maps to `medium`; explicit `medium`, `high`, `xhigh` succeeded | **No observed cached-token telemetry** for same-mode or cross-mode repeats. Do not assume OpenAI prompt-cache warmth for this model until separately confirmed. |
| `openai/gpt-5.5` | 56 calls, core matrix | omitted, off-as-omitted, `none`, `low`, `medium`, `high`, `xhigh` succeeded | Best-effort automatic cache. Same-mode repeats usually hit except explicit `none`, which did not hit in this run. Cross-mode hits are inconsistent enough that estimator should treat reasoning changes conservatively. |
| `openai/gpt-4.1-mini` | 4 calls, no-reasoning same-mode probes | omitted/off-as-omitted succeeded | No reasoning mode distinction; same-mode repeats hit. |
| `openai/o3` | 56 calls, core matrix | omitted/off-as-omitted, `low`, `medium`, `high` succeeded; `none` and `minimal` rejected | Automatic cache hits observed. `none`/`minimal` should not be advertised as explicit levels. Reasoning changes can affect hit/miss timing; treat effort changes conservatively. |
| `openai/o4-mini` | 56 calls, core matrix | omitted/off-as-omitted, `low`, `medium`, `high` succeeded; `none` and `minimal` rejected | Automatic cache hits observed. Three transient provider errors also occurred, but successful rows still show cache reads. Treat effort changes conservatively. |
| `openai/gpt-5.4-mini` | 64 calls, core matrix | omitted/off-as-omitted, `none`, `low`, `medium`, `high`, `xhigh` succeeded; `minimal` rejected | Clearer effort-sensitive pattern: off-ish modes share, while non-off effort modes generally warm separately and hit when the same effort recurs. |
| `openai/gpt-5.4-nano` | 104 calls, full matrix | omitted/off-as-omitted, `none`, `low`, `medium`, `high`, `xhigh` succeeded; `minimal` rejected | Full matrix confirmed the same pattern as mini: off-ish modes share, non-off efforts warm separately, same effort recurs hit. |
| `anthropic/claude-opus-4-8` | 52 calls, core matrix | omitted, disabled/off, adaptive `low`, `medium`, `high`, `xhigh` succeeded | Explicit cache-control writes/reads observed. Omitted and disabled share; adaptive non-off efforts write/read as separate cache identities. |
| `anthropic/claude-sonnet-4-6` | 44 calls, core matrix | omitted, disabled/off, adaptive `low`, `medium`, `high` succeeded | Same pattern as Opus: omitted/disabled share; adaptive non-off efforts are effort-sensitive. |
| `anthropic/claude-haiku-4-5` | 44 calls, core matrix | omitted, disabled/off, budget `low`, `medium`, `high` succeeded | Budget-thinking probes shared the cached system block across off/non-off variants more than adaptive models did. For routing estimates, conservative effort scoping is still safer unless we model this family separately. |
| `fireworks/deepseek-ai/DeepSeek-V4-Pro` | 56 calls, core matrix | omitted/off-as-omitted, `none`, `low`, `medium`, `high` succeeded; `minimal` rejected | Automatic cache hits observed across reasoning variants. `minimal` should not be advertised. |
| `fireworks/deepseek-ai/DeepSeek-V4-Flash` | 56 calls, core matrix | omitted/off-as-omitted, `none`, `low`, `medium`, `high` succeeded; `minimal` rejected | Same as DeepSeek V4 Pro. |
| `fireworks/zai-org/GLM-5.2` | 56 calls, core matrix | omitted/off-as-omitted, `none`, `low`, `medium`, `high` succeeded; `minimal` rejected | Automatic cache hits observed across reasoning variants, with a few tiny partial hits before full-prefix hits. `minimal` should not be advertised. |
| `fireworks/nvidia/Nemotron-120B-A12B` | 26 calls, availability probe | none; all calls failed | Live endpoint returned `Model not found, inaccessible, and/or not deployed`. Remove from catalog in the separate cleanup PR. |

## Raw Evidence

Verdict-grade files:

- `results/reasoning-cache-2026-07-07T03-20-18-797Z.jsonl` and
  `results/reasoning-cache-2026-07-07T03-20-18-797Z-summary.json`:
  full-matrix `openai/gpt-5.4-nano`.
- `results/reasoning-cache-2026-07-07T03-40-43-629Z.jsonl` and
  `results/reasoning-cache-2026-07-07T03-40-43-629Z-summary.json`:
  OpenAI core matrix for `gpt-5.5-pro`, `gpt-5.5`, `gpt-4.1-mini`, `o3`,
  `o4-mini`, and `gpt-5.4-mini`.
- `results/reasoning-cache-2026-07-07T03-40-50-164Z.jsonl` and
  `results/reasoning-cache-2026-07-07T03-40-50-164Z-summary.json`:
  Anthropic core matrix for Opus, Sonnet, and Haiku.
- `results/reasoning-cache-2026-07-07T03-40-57-608Z.jsonl` and
  `results/reasoning-cache-2026-07-07T03-40-57-608Z-summary.json`:
  Fireworks core matrix for DeepSeek V4 Pro, DeepSeek V4 Flash, GLM 5.2, and
  the unavailable Nemotron catalog entry.

Scratch directories:

- `results/scratch-invalid/`: early runs with invalid OpenAI
  `prompt_cache_key` values.
- `results/scratch-nonisolated/`: early runs before sequence-level prompt
  isolation.
- `results/scratch-shared-prefix/`: run where the isolation key was appended
  after a common prefix, allowing cross-sequence cache contamination.
- `results/scratch-interrupted/`: interrupted broad OpenAI run superseded by
  the bounded OpenAI core run above.

Use `node analyze_results.mjs <jsonl...>` from this directory to render compact
per-model/per-sequence summaries.

## Important Nuances

OpenAI cache telemetry is best-effort. Even with stable prompt text and
`prompt_cache_key`, some repeated calls miss. Do not infer a precise cache key
from one miss. The stable finding is weaker but useful: some models clearly
separate cache warmth by reasoning effort (`gpt-5.4-mini`/`nano`), and some
levels advertised or assumed by metadata are rejected live.

The OpenAI results here are direct Responses API calls that explicitly set
`prompt_cache_key` to the row's `provider_cache_key`. They do not validate Pi's
final outgoing payload shape. The production router path passes `conversationId`
as Pi `sessionId`, which is intended to serialize into OpenAI prompt-cache
fields; validating that exact path should be a separate router/Pi-path probe if
needed.

Anthropic explicit caching bills the cached system block differently from the
uncached message tail. The live rows show the expected write/read split:
`cache_creation_input_tokens` on first use, then `cache_read_input_tokens` on
repeat. Adaptive-thinking Opus/Sonnet show stronger effort-sensitive cache
identity than budget-thinking Haiku.

Fireworks usage returns cached prompt tokens through the OpenAI-compatible
`prompt_tokens_details.cached_tokens` field. For the tested Fireworks models,
cache reads are visible without a write fee, and session-affinity headers were
sent by the harness.

## Metadata Corrections Suggested

These are follow-up code changes, not part of this investigation artifact:

- Remove `minimal` from `openai/gpt-5.4-mini` and `openai/gpt-5.4-nano`.
- Do not advertise explicit `none` or `minimal` for `openai/o3` and
  `openai/o4-mini`; omission/off-as-omitted still succeeds.
- Remove `minimal` from the current Fireworks DeepSeek and GLM exposed levels.
  Live errors indicate `low`, `medium`, `high`, `xhigh`, `max`, and `none` are
  likely accepted by at least some Fireworks endpoints, but this run only
  verified `none`, `low`, `medium`, and `high`.
- Remove `fireworks/nvidia/Nemotron-120B-A12B` from the catalog in the separate
  cleanup PR.

## Estimator And Cache-Graph Implications

For fixed-turn estimates, the safest first pass is to scope warm-prefix hits by
the effective provider reasoning payload. That may under-estimate warmth for
Fireworks, Haiku budget thinking, and some OpenAI best-effort cases, but it
avoids over-estimating reuse when changing reasoning effort clearly creates a
fresh cache path.

Recommended future shape:

- Add a provider/model metadata field for cache identity behavior, for example
  `reasoning_cache_scope = "shared" | "effort_sensitive" | "unknown"`.
- Until that exists, include the effective reasoning payload in the prefix-hit
  fingerprint for routing estimates.
- Keep storing observed provider usage counters. Telemetry should override the
  heuristic whenever available.
- Track unsupported live variants separately from static metadata so Bugbot or
  regression tests can catch catalog drift.
