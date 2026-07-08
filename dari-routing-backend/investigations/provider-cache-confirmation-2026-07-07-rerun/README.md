# Provider Cache Confirmation — Rerun (2026-07-07)

Full re-execution of the provider-direct cache-identity validation across **all
exposed router models**, with fresh run IDs, fresh isolation keys, and fresh
provider calls. Sibling artifacts:

- `../reasoning-cache-2026-07-06/` — original investigation (read-only context;
  not modified here).
- `../provider-cache-confirmation-2026-07-07/` — first confirmation pass this
  week (not modified here). The harness scripts in `scripts/` are byte-identical
  copies of that pass's validated harness; every conclusion in this directory is
  re-derived from **this rerun's own raw data**.

## Question

When two otherwise byte-identical prompts (same cached prefix, same cache
key/session) differ only in the **reasoning/thinking configuration**, do they
share one provider cache identity, or does changing reasoning create a separate
one?

## Method (summary — see scripts for exact payloads)

- **Prefix:** 170 fixed lines (~6.7k GPT tokens / ~12.3k Claude tokens /
  ~6.9k GLM tokens), above every provider cache minimum. A per-sequence
  isolation key is **prepended**, so sequences can never share a warmed prefix,
  including across runs (the key embeds the run ID).
- **Transports (match Dari/Pi):** OpenAI Responses + `prompt_cache_key`;
  Anthropic Messages + `cache_control:{type:ephemeral}` on the system block;
  Fireworks Chat Completions + `session_id`/`x-session-affinity`/
  `x-client-request-id` headers.
- **Reasoning payloads (match Dari/Pi):** OpenAI `reasoning.effort` (omitted →
  field absent); Anthropic adaptive (`thinking.type=adaptive` +
  `output_config.effort`) for Opus/Sonnet, budget (`thinking.type=enabled` +
  `budget_tokens`) for Haiku, `off` → `thinking.type=disabled`; Fireworks
  `reasoning_effort` (omitted/off → absent).
- **Telemetry:** OpenAI `usage.input_tokens_details.cached_tokens`; Anthropic
  `cache_creation_input_tokens`/`cache_read_input_tokens`; Fireworks
  `prompt_tokens_details.cached_tokens`.

### Two stages

1. **Matrix** (`scripts/probe.py`) — per model: variant support probes,
   same-mode baselines, off↔effort interleaves, effort↔effort, triad.
2. **Decisive isolation** (`scripts/decisive.py`) — warm ONE anchor variant to
   steady state (controls OpenAI's write→read propagation delay), then send a
   **never-before-used** cross variant on the same key:
   - cross **reads** the anchor-warmed prefix ⇒ shared;
   - cross **misses/re-writes** while the anchor keeps reading ⇒ effort-keyed.

## Files

```
README.md                      this file
findings.md                    verdicts + estimator implications (this rerun's data)
scripts/{probe,decisive,analyze}.py
results/provcache-*-rerun.jsonl    raw matrix rows (per provider)
results/decisive-*.jsonl           raw decisive-isolation rows
results/glm-settle-*.jsonl         GLM heavy-warm settle test
results/nemotron-confirm.jsonl     availability check
results/analysis-summary.json      machine summary (analyze.py)
results/verdicts.json              machine-readable verdicts
results/log-*.txt                  run logs
```

## Reproduce

```bash
export OPENAI_API_KEY=... ANTHROPIC_API_KEY=... FIREWORKS_API_KEY=...
PROBE_ONLY_PROVIDER=openai PROBE_RUN_TAG=openai-rerun python3 scripts/probe.py
PROBE_WARM=4 python3 scripts/decisive.py openai/gpt-5.4-nano,omitted,high anthropic/claude-opus-4-8,low,high
python3 scripts/analyze.py results/provcache-*.jsonl
```

Notes: Fireworks 1010-blocks the default urllib User-Agent (harness sends a
browser UA); python.org Python 3.13 needs an explicit CA bundle (harness wires
certifi / `/etc/ssl/cert.pem`). No secrets are stored here. No subagents were
used; the three provider matrix runs executed in parallel as local background
processes with `source_agent=main-fable`.
