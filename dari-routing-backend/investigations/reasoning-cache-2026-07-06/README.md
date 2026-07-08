# Reasoning Cache Identity Investigation

Live-provider investigation for prompt-cache behavior when reasoning configuration
changes between otherwise identical requests.

## Scope

Use the persisted router model catalog as the source of truth:

- OpenAI: `gpt-5.5-pro`, `gpt-5.5`, `gpt-4.1-mini`, `o3`, `o4-mini`,
  `gpt-5.4-mini`, `gpt-5.4-nano`
- Anthropic: `claude-opus-4-8`, `claude-sonnet-4-6`, `claude-haiku-4-5`
- Fireworks: `DeepSeek V4 Pro`, `DeepSeek V4 Flash`, `GLM 5.2`,
  `Nemotron-120B-A12B`

`Nemotron-120B-A12B` is still present in the catalog at the time of this
investigation, but live Fireworks model lookup is expected to fail until the
separate catalog cleanup PR removes it.

## What Is Recorded

Every provider call records:

- router model id, provider model id, provider, and reasoning variant
- provider cache-key transport: OpenAI direct probes send
  `prompt_cache_key`, Anthropic probes use `cache_control` on the system block,
  and Fireworks probes send session-affinity headers
- the exact provider-side reasoning payload used for that variant
- sequence name and step index
- provider token counters: input/prompt tokens, cached/read/write tokens, output
  tokens, and reasoning/thinking tokens when available
- status/error and latency

Raw rows are JSONL so they can feed later estimator/cache-graph analysis.

Final verdicts are in [findings.md](findings.md). Use that file as the entry
point before inspecting raw result rows.

Each sequence receives a unique prompt-isolation line as the **first** line of
the system prompt. The prompt is identical within a sequence and different from
the first token across sequences, so an `A -> B -> A -> B` sequence tests only
that sequence's cache behavior and cannot accidentally reuse a common prefix
warmed by an earlier sequence in the same run.

Variant names are investigation labels, not always literal provider fields:

- OpenAI `off` means the reasoning option is omitted, matching the current Dari
  runtime behavior when requested reasoning resolves to `off`.
- OpenAI `none` sends provider-literal `reasoning.effort = "none"` when probing
  whether provider-explicit non-reasoning differs from omitted reasoning.
- Anthropic `off` sends `thinking.type = "disabled"`; `omitted` sends no
  thinking field and is useful for detecting provider defaults.
- Fireworks `off` omits `reasoning_effort`, matching the current Dari runtime;
  `none` sends provider-literal `reasoning_effort = "none"`.

## Cache-Key Transport

The direct OpenAI probe path sends `prompt_cache_key` on every Responses request.
The value is the row's `provider_cache_key`, and the same value is also embedded
as the first line of the prompt to prevent accidental cross-sequence prefix
reuse. This intentionally mirrors the important production invariant, where the
router passes `conversationId` as Pi `sessionId` and Pi serializes that into
OpenAI prompt-cache/session fields.

This investigation does **not** prove Pi's final outgoing payload shape. It
proves provider behavior under direct Responses calls with `prompt_cache_key`.
If we need to validate the complete production path, run a router/Pi-path probe
after this one.

## Sequence Families

The harness runs:

- same-mode warmup: `A -> A`
- off/non-off alternating: `A -> B -> A -> B`
- off/non-off stress: `A -> B -> B -> A -> B -> A`
- multi-mode repeat: `A -> B -> C -> A -> B -> C`
- all-variant repeat: every viable variant once, then repeated in the same order

Rows that remain ambiguous should be rerun with a longer wait or smaller variant
set until the verdict is clear.

## Verdict-Grade Runs

- `results/reasoning-cache-2026-07-07T03-20-18-797Z.*` — full matrix for
  `openai/gpt-5.4-nano`.
- `results/reasoning-cache-2026-07-07T03-40-43-629Z.*` — OpenAI core matrix for
  every other exposed OpenAI router model.
- `results/reasoning-cache-2026-07-07T03-40-50-164Z.*` — Anthropic core matrix.
- `results/reasoning-cache-2026-07-07T03-40-57-608Z.*` — Fireworks core matrix,
  including the unavailable Nemotron catalog entry.

Scratch subdirectories under `results/` are intentionally retained for audit
history, but should not be treated as verdict-grade evidence.

## Commands

Run the compact analyzer from `dari-routing-backend/`:

```bash
node investigations/reasoning-cache-2026-07-06/analyze_results.mjs \
  investigations/reasoning-cache-2026-07-06/results/reasoning-cache-2026-07-07T03-40-43-629Z.jsonl
```

Run the live harness with provider keys already exported:

```bash
REASONING_CACHE_ONLY_MODELS='openai/gpt-5.5,openai/o3' \
REASONING_CACHE_SEQUENCE_PROFILE=core \
REASONING_CACHE_WAIT_MS=6000 \
REASONING_CACHE_FETCH_TIMEOUT_MS=90000 \
node investigations/reasoning-cache-2026-07-06/live_reasoning_cache_probe.mjs
```
