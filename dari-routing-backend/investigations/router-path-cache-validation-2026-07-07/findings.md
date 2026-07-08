# Findings — Router/Pi-Path Cache Validation (2026-07-07)

End-to-end validation through the **local Dari routing runtime** (heuristic
single-model routers, BYOK keys, current branch head), answering two questions
the provider-direct probes could not:

1. Do pi-ai's `supportedThinkingLevels` (and Dari's reasoning mapping) match the
   live provider accept/reject behavior?
2. Does the cache-identity behavior (effort-keyed vs shared) reproduce when
   **Pi prepares the payload** and the cache key comes from the router's
   `conversationId → sessionId` machinery?

Scope: `gpt-5.4-nano`, `gpt-4.1-mini`, `sonnet-4-6`, `haiku-4-5`, `GLM-5.2`
(+ offline metadata audit of every exposed model). `gpt-5.5-pro` and Nemotron
excluded by instruction.

## Question 1 — metadata/mapping vs live providers

Offline audit (`modelMetadataLookup(configs)` exactly as `server.ts` calls it,
plus `effectiveReasoningForModel` per requested level), diffed against the
live-provider accept/reject table from the provider-direct reruns:

| Case | pi-ai/Dari | Live provider | Verdict |
| --- | --- | --- | --- |
| `gpt-4.1-mini` explicit efforts | levels `["off"]` → Dari **rejects `low` before provider** (400 `unsupported_reasoning_effort`, no provider call — E2E-confirmed, no stored row created) | provider also rejects `low` | ✅ correctly gated |
| `minimal` on `o3`, `o4-mini`, `gpt-5.4-mini`, `gpt-5.4-nano` | pi-ai **exposes `minimal`** → Dari forwards `reasoning.effort=minimal` | provider **rejects** (nano E2E: OpenAI 400 *"'minimal' is not supported with the 'gpt-5.4-nano' model. Supported values are: 'none', 'low', …"* surfaced as Dari 502 `provider_execution_failed`) | ❌ **over-exposed** — should be a pre-provider Dari 400 |
| `minimal` on Fireworks DeepSeek Pro/Flash, GLM-5.2 | pi-ai exposes `minimal` | provider rejects (provider-direct, 400) | ❌ **over-exposed** |
| `minimal` on Anthropic Opus/Sonnet/Haiku | pi-ai exposes `minimal` | **accepted** (sonnet E2E via Pi: 200, wrote cache) | ✅ fine |
| GLM `max` | not representable (not in pi-ai levels, not in Dari enum) | provider accepts `max` | ⚠️ conservative gap |
| `xhigh` | only `gpt-5.5`, `gpt-5.4-mini/nano`, `opus-4-8` expose it; others Dari-reject | matches live where tested | ✅ |
| omitted / `off` | both map to "omit reasoning field" (off-ish bucket) | accepted everywhere | ✅ |

Full dump: `results/log-meta-audit` section of the run logs / `scripts` (the
audit script queries the real pi-ai registry + the same catalog-config path the
router uses, including the Fireworks `model_configs` overlay).

**Recommended metadata fixes** (matches the provider-direct recommendations,
now E2E-proven): remove `minimal` from o3, o4-mini, gpt-5.4-mini, gpt-5.4-nano,
and the three Fireworks models; keep `minimal` for Anthropic; optionally add
`max` for GLM-5.2 (requires extending Dari's `ReasoningEffort` enum, so defer
unless needed).

## Question 2 — cache identity through the real router/Pi path

### Key router mechanic discovered first

**Identical-repeat requests rotate `conversationId`** — a stored prefix entry
includes the assistant reply (one level deeper than the request), so a repeat at
the same depth never matches; only an **extension** of the conversation reuses
the conversation. Since Pi's `sessionId` (= OpenAI `prompt_cache_key` =
Fireworks affinity key) is the conversationId, identical repeats get fresh cache
keys and OpenAI/Fireworks show `rd=0` every time (first E2E run,
`results/rpath-2026-07-07T18-26-14.jsonl`). This is expected for real agent
traffic (which extends conversations) but worth knowing: **replaying the same
request does not warm OpenAI/Fireworks caches through the router.** Anthropic is
unaffected (its cache is content-addressed via `cache_control`, not keyed).

### Extension-mode results (stable conversation, growing chain)

`results/rpath-extend-2026-07-07T18-33-04.jsonl` — one conversation per model,
six extending turns, effort flipped at turns 4 and 6:

```
nano  (conv c4896de2, prefix_depth 2→10, warm tracked 4608→4736):
  t1 omitted rd=0 | t2 omitted rd=3840 | t3 omitted rd=3840
  t4 HIGH   rd=0   <- first-ever high on a warm conversation: MISS
  t5 omitted rd=3840 | t6 HIGH rd=3840  <- high partition now warm
GLM   (conv 7ed7bbb6):
  t1 omitted rd=0 | t2 rd=5234 | t3 rd=5251
  t4 HIGH   rd=5268  <- first-ever high READS the warm prefix
  t5 omitted rd=5285 | t6 HIGH rd=5302
```

Fixed-repeat mode for Anthropic (content-addressed, key rotation irrelevant;
`results/rpath-2026-07-07T18-26-14.jsonl`):

```
sonnet: low wr=7389 | low rd=7389 | low rd=7389
        HIGH wr=7389 (REWRITE) | low rd=7389 | HIGH rd=7389
haiku:  low wr=7411 | low rd=7411 | low rd=7411
        HIGH wr=7411 (REWRITE) | low rd=7411 | HIGH rd=7411
```

### Verdicts through the production path

| Model | Provider-direct | Router/Pi path | Agreement |
| --- | --- | --- | --- |
| `openai/gpt-5.4-nano` | effort_keyed | **effort_keyed** (t4 miss, t6 own-partition hit) | ✅ same |
| `fireworks/zai-org/GLM-5.2` | shared | **shared** (t4 full read) | ✅ same |
| `anthropic/claude-sonnet-4-6` | effort_keyed (adaptive) | **effort_keyed** (cross-effort rewrite) | ✅ same |
| `anthropic/claude-haiku-4-5` | shared (budget, system-block cache) | **effort_keyed** (cross-effort rewrite) | ❌ **differs — production is effort-keyed** |

### The Haiku discrepancy, explained

The provider-direct probe put `cache_control` on the **system** block; Anthropic
docs state cached system prompts/tools are reused when thinking parameters
change — hence "shared". Pi places `cache_control` on **message** content (the
stored rows show `input_tokens` of only 3–10 with the entire ~7.4k-token prompt
inside the cached block of the user message), and thinking-parameter changes
**do invalidate message cache breakpoints**. So under Pi's actual serialization,
**every Anthropic reasoning model behaves effort-keyed in production**, Haiku
included. This is exactly the payload-preparation difference the router-path
validation existed to catch.

## Consolidated production classification (for estimator/metadata)

| `reasoning_cache_scope` (production) | Models |
| --- | --- |
| `effort_keyed` | all OpenAI reasoning models (`gpt-5.5`, `gpt-5.4-mini/nano`, `o3`, `o4-mini`) **and all Anthropic models** (`opus-4-8`, `sonnet-4-6`, **`haiku-4-5`**) |
| `shared` | Fireworks (`DeepSeek-V4-Pro`, `DeepSeek-V4-Flash`, `GLM-5.2`) |
| `n/a` | `gpt-4.1-mini` (single mode, correctly gated) |

Off-ish variants (omitted/off) share with each other everywhere tested.

Note: Haiku's classification is a property of **Pi's cache_control placement**,
not of the model. If Pi ever moves the cache breakpoint to the system block,
Haiku (budget thinking) would flip back to `shared`; Opus/Sonnet (adaptive)
stay effort-keyed regardless.

## Handoff questions answered

1. **Does router/Pi send a stable cache key?** Yes — for extending
   conversations. `X-Dari-Conversation-Id` stayed constant across 6 turns and
   OpenAI/Fireworks cache reads prove the key reached the provider. Identical
   repeats rotate the key (documented above).
2. **Key derived from conversationId?** Yes — behaviorally confirmed (cache
   reads appear exactly when conversation reuse kicks in, `prefix_depth`
   2→4→…→10).
3. **Does cached-token telemetry match provider-direct?** Yes for OpenAI /
   Fireworks / Anthropic adaptive; **no for Haiku** (see above) — production is
   stricter, never looser.
4. **Reasoning payload mapping vs direct probes?** OpenAI identical
   (`reasoning.effort`, omitted = absent). Fireworks identical
   (`reasoning_effort`). Anthropic differs in cache placement (message-block
   `cache_control` vs the probe's system-block) — which is the Haiku delta.
5. **Should estimator/cache-graph conclusions change?** Yes, one delta on top of
   the provider-direct recommendations: classify **Haiku as `effort_keyed`** in
   production. Everything else confirmed. The `minimal` over-exposure should be
   fixed in metadata so Dari 400s before the provider does.

## Files

```
README.md, findings.md
scripts/e2e_driver.py       fixed-repeat sequences + metadata-gate E2E checks
scripts/e2e_extend.py       extension-mode sequences (stable conversation)
results/rpath-2026-07-07T18-26-14.jsonl        raw calls + stored rows (run 1)
results/rpath-extend-2026-07-07T18-33-04.jsonl raw calls + stored rows (run 2)
results/log-e2e.txt, results/log-extend.txt    human-readable logs
```

Routers used (local Compose, heuristic price-only, single model each):
`rpath-nano`, `rpath-41mini`, `rpath-sonnet`, `rpath-haiku`, `rpath-glm`.
