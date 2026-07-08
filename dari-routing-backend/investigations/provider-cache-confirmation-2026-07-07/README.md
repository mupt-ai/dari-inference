# Provider Cache Confirmation (2026-07-07)

Independent, provider-direct re-validation of prompt-cache behavior across **all
exposed router models**, focused on one question:

> When two otherwise byte-identical prompts (same cached prefix, same cache
> key/session) differ only in the **reasoning/thinking configuration**, do they
> share one provider cache, or does changing reasoning create a separate cache
> identity?

This is a sibling to `../reasoning-cache-2026-07-06/`. That investigation's raw
results are **not** modified here. This directory re-derives the conclusions with
an independent harness and a decisive isolation test.

## Why re-run

The prior investigation concluded some OpenAI models (`gpt-5.4-mini/nano`) and
Anthropic adaptive models (Opus/Sonnet) are **effort-sensitive**. Two reasons to
re-check:

1. **Provider priors.** OpenAI/Fireworks caches key on the input **prefix
   content**; `reasoning_effort` is not prefix content, so a-priori it should not
   partition the cache. Anthropic docs say changing thinking params invalidate
   **message** cache breakpoints but **reuse cached system prompts/tools** — and
   Dari/Pi cache the *system* block.
2. **Methodology.** OpenAI prompt caching is best-effort and has a
   write→read **propagation delay**: the first repeat of a warmed prefix often
   misses regardless of reasoning. A cross-mode conclusion drawn from a single
   post-warm call can mistake that delay for effort partitioning. The decisive
   test below controls for it.

## Method

- **Prefix:** 170 fixed lines (~6.7k GPT tokens, ~12.3k Claude tokens), well
  above every provider minimum. A per-sequence isolation key is **prepended**, so
  no two sequences can share a warmed prefix (byte-distinct first tokens).
- **Cache-key transport (matches Dari/Pi):**
  - OpenAI: Responses API + `prompt_cache_key`.
  - Anthropic: Messages API + `cache_control: {type: ephemeral}` on the system block.
  - Fireworks: OpenAI-compatible Chat Completions + `session_id` /
    `x-session-affinity` / `x-client-request-id` headers.
- **Reasoning payloads (matches Dari/Pi):**
  - OpenAI: omitted → no `reasoning`; explicit → `reasoning.effort=<level>`.
  - Anthropic adaptive (Opus/Sonnet): `thinking.type=adaptive` +
    `output_config.effort=<level>`; budget (Haiku): `thinking.type=enabled` +
    `budget_tokens`; `off` → `thinking.type=disabled`; omitted → none.
  - Fireworks: `reasoning_effort=<level>` (omitted/off → none).
- **Telemetry:** OpenAI `usage.input_tokens_details.cached_tokens`; Anthropic
  `cache_creation_input_tokens` (write) / `cache_read_input_tokens` (read);
  Fireworks `prompt_tokens_details.cached_tokens`.
- **Support probe:** each candidate reasoning variant is called once; rejects
  (HTTP 400) are recorded and skipped.

### Two-stage design

1. **Matrix (`scripts/probe.py`)** — per model: same-mode baselines (`same-X`),
   off↔effort interleaves (`alt-omitted-X`), effort↔effort (`alt-low-high`), and
   a triad. Position-aware, replicated. Reveals the pattern but the interleave
   confounds "shared" vs "reads-own-prior-write."
2. **Decisive isolation (`scripts/decisive.py`)** — warm ONE anchor variant to
   steady state, then send a **never-before-used** cross variant on the same key.
   - Cross **reads** the anchor-warmed prefix ⇒ **shared**.
   - Cross **misses/re-writes** while a following anchor still reads ⇒
     **effort-sensitive**.

## Files

```
README.md                     this file
findings.md                   provider/model verdicts + estimator implications
scripts/probe.py              matrix harness (provider-direct)
scripts/decisive.py           decisive isolation test
scripts/analyze.py            position-aware summary of any provcache-*.jsonl
results/provcache-*.jsonl     raw matrix rows (one per provider run)
results/decisive-*.jsonl      raw decisive-isolation rows
results/analysis-summary.json machine summary from analyze.py
results/log-*.txt             human-readable run logs
```

## Reproduce

```bash
export OPENAI_API_KEY=... ANTHROPIC_API_KEY=... FIREWORKS_API_KEY=...
cd .../investigations/provider-cache-confirmation-2026-07-07
# matrix (per provider; runs are independent)
PROBE_ONLY_PROVIDER=anthropic PROBE_RUN_TAG=anthropic python3 scripts/probe.py
# decisive isolation
PROBE_WARM=4 python3 scripts/decisive.py openai/gpt-5.4-nano,omitted,high anthropic/claude-opus-4-8,low,high
# analyze
python3 scripts/analyze.py results/provcache-*.jsonl
```

Env knobs: `PROBE_ONLY_PROVIDER`, `PROBE_ONLY_MODELS`, `PROBE_REPEAT`,
`PROBE_ALT_PAIRS`, `PROBE_WARM`, `PROBE_WAIT_MS`, `PROBE_MAX_OUT`.

## Notes

- Fireworks sits behind Cloudflare, which 1010-blocks the default
  `Python-urllib` User-Agent; the harness sends a browser UA.
- Homebrew/python.org Python 3.13 needs an explicit CA bundle (`certifi` or
  `/etc/ssl/cert.pem`); the harness wires this up.
- No subagents were used: a single validated harness kept methodology consistent
  across providers; the three provider runs executed in parallel as background
  processes.
- No secrets are stored in this directory.
