# Routing Investigations

Live-provider and router-path validation artifacts behind the routing
runtime's reasoning and cache behavior: the `reasoning_cache_scope` map, the
reasoning-bucket warm-prefix gating, the supported-thinking-level corrections,
the omitted-to-medium default, and the off-means-off wire mapping. Referenced
from `dari-routing-backend/src/cost.md` ("Reasoning effort and caching") and
the comments in `dari-routing-backend/src/model_runtime_overrides.ts`.

Each directory is a self-contained investigation: README (method), findings,
the harness scripts used, and raw JSONL evidence for every provider call.
Raw rows are the proof behind the verdicts — treat them as append-only history
and start a sibling directory for follow-up work rather than editing results.

| Directory | What it established |
| --- | --- |
| [`reasoning-cache-2026-07-06/`](./reasoning-cache-2026-07-06/) | Original probe: whether changing reasoning config changes provider cache identity, across all exposed router models. |
| [`provider-cache-confirmation-2026-07-07/`](./provider-cache-confirmation-2026-07-07/) | Independent confirmation with a decisive anchor-warm / first-ever-cross design; per-model cache-scope verdicts. |
| [`provider-cache-confirmation-2026-07-07-rerun/`](./provider-cache-confirmation-2026-07-07-rerun/) | Full re-execution (fresh keys/prefixes): replicated every verdict, upgraded o3 / gpt-5.4-mini / DeepSeek-Pro to decisive grade. |
| [`router-path-cache-validation-2026-07-07/`](./router-path-cache-validation-2026-07-07/) | Same questions through the real router/Pi path: metadata-gate E2E, Haiku's placement-dependent scope flip, conversation-rotation nuance. |

## How the investigations were run

General methodology, common to all four (each directory's README has the
specifics and exact payload shapes):

- **Provider-direct probes** call OpenAI (Responses), Anthropic (Messages), and
  Fireworks (Chat Completions) with payloads shaped to match what Dari/pi-ai
  sends: the same cache-key transports (`prompt_cache_key`, system-block
  `cache_control`, session-affinity headers) and the same reasoning payload
  forms per provider. Router-path validation repeats the questions through a
  local Compose stack so pi-ai builds the real payloads.
- **Prefix isolation:** every sequence uses a byte-stable ~5-7k-token prompt
  with a per-sequence isolation key *prepended*, so no two sequences (or runs)
  can ever share a warmed prefix.
- **Decisive design:** interleaved matrices reveal patterns but confound
  "shared cache" with "each variant reads its own prior write", so verdicts
  rest on isolation tests: warm ONE anchor variant to steady state (controls
  OpenAI's write-to-read propagation delay), then send a never-before-used
  cross variant on the same key. Cross reads warm = shared; cross
  misses/re-writes while the anchor still reads = effort-keyed.
- **Ground truth is provider usage telemetry**, never inference: OpenAI
  `cached_tokens`, Anthropic `cache_creation/cache_read_input_tokens`,
  Fireworks `prompt_tokens_details.cached_tokens`. Every call is recorded as a
  raw JSONL row (model, sequence, variant, cache key, payload description,
  status, full usage).
- **Variant support probes** send each candidate reasoning level once and
  record exact provider rejections before the cache sequences run.
- **Replication:** the confirmation pass was fully re-executed with fresh
  isolation keys (the `-rerun` directory); every verdict replicated.

Running the harnesses needs only the three provider API keys exported as
`OPENAI_API_KEY` / `ANTHROPIC_API_KEY` / `FIREWORKS_API_KEY` (spend is a few
cents per run); the router-path scripts additionally need the local Compose
stack from the repo root.

Headline conclusions (details and raw rows in each findings.md):

- OpenAI reasoning models and all Anthropic models partition their prompt
  cache by effective reasoning effort; Fireworks does not. Partitions coexist:
  A -> B -> A reuses A's still-warm entry.
- Anthropic Haiku is effort-keyed **because** pi-ai places `cache_control` on
  message blocks; under a system-block breakpoint its budget-thinking cache
  would be shared. Revalidate if pi-ai's placement changes.
- Providers reject `reasoning_effort=minimal` on o3, o4-mini, gpt-5.4-mini/nano
  and Fireworks DeepSeek/GLM despite registry metadata; o3/o4-mini have no
  true off at all (omission still reasons, `none` rejected).
- gpt-5.5 and Fireworks DeepSeek think by default when the field is omitted;
  their true off is provider-literal effort `none`.
- Identical-repeat requests rotate `conversationId`, so only extending
  conversations warm OpenAI/Fireworks caches through the router.
