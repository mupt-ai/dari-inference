# Router-Path Cache Validation Handoff

This note is for a follow-up agent validating whether the reasoning/cache
findings still hold when requests go through the actual Dari router/Pi path.

## Important Instruction

Do **not** overwrite, delete, rename, or append to the existing investigation
results under:

```text
dari-routing-backend/investigations/reasoning-cache-2026-07-06/
```

Create a separate sibling investigation directory, for example:

```text
dari-routing-backend/investigations/router-path-cache-validation-2026-07-07/
```

Write all new scripts, raw JSONL, summaries, notes, and scratch output there.

## Why This Follow-Up Exists

The existing investigation tested provider behavior directly:

- OpenAI: direct Responses API calls with `prompt_cache_key`
- Anthropic: direct Messages API calls with `cache_control`
- Fireworks: direct OpenAI-compatible calls with session-affinity headers

That is useful provider-level evidence, but it bypasses the production routing
path:

```text
router request
  -> server.ts conversationId
  -> pi.ts completeModel/streamModel
  -> pi_options.ts sessionId
  -> pi-ai provider payload
  -> provider usage/cached-token telemetry
```

The main question to confirm is:

> Does the actual router/Pi path send the same effective OpenAI prompt-cache
> signal as the direct probe, and do cached-token counters behave the same?

## What Is Already Known

Production code appears to pass a cache/session key correctly:

- `server.ts` creates or reuses `conversationId`.
- Provider calls pass `sessionId: conversationId`.
- `pi.ts` passes that `sessionId` into `buildOptions`.
- `pi_options.ts` documents that `sessionId` feeds OpenAI `prompt_cache_key` and
  Fireworks session-affinity headers inside `pi-ai`.
- `server.test.ts` asserts that selector/provider calls carry the conversation id
  as Pi `sessionId`.

The direct probe also did send OpenAI `prompt_cache_key`:

```js
const body = {
  model: model.nativeModel,
  prompt_cache_key: providerCacheKey,
  input: [...],
  max_output_tokens: ...,
  store: false,
};
```

Future direct-probe rows now include `cache_key_transport`, but existing saved
rows predate that field.

## Validation Goals

1. Confirm the actual router/Pi path sends a stable OpenAI cache key across
   repeated turns.
2. Confirm that the key is derived from/reuses `conversationId` as intended.
3. Confirm OpenAI provider usage returns `cached_tokens` through the router/Pi
   path for repeated same-mode requests.
4. Confirm reasoning payloads sent by the router/Pi path match the direct probe
   for each tested model/variant.
5. Identify any differences caused by Pi serialization, streaming vs
   non-streaming, `store`, metadata, message conversion, or model config.

## Recommended Test Scope

Start small before repeating the full matrix.

Minimum OpenAI models:

- `openai/gpt-5.4-mini` or `openai/gpt-5.4-nano`: should show cache hits and
  rejects `minimal`.
- `openai/gpt-5.5`: should show same-mode hits for most variants, but `none`
  may remain ambiguous.
- `openai/gpt-5.5-pro`: direct probe showed no cached-token telemetry; confirm
  whether router/Pi path changes that.
- `openai/o3` or `openai/o4-mini`: should reject `none`/`minimal` and cache
  same-mode repeats for supported levels.

Recommended sequences:

- Same-mode repeat: `A -> A`
- Off/non-off repeat: `off -> medium -> off -> medium`
- Triad repeat: `off -> medium -> high -> off -> medium -> high`

Use stable prompt text above 1024 tokens, preferably around the previous probe's
4.5k-5k token range. Keep the prompt prefix byte-identical within a sequence.

## Two Possible Validation Approaches

### Approach A: Instrument Pi Payload Locally

Best for confirming the exact outgoing payload.

1. Add temporary local-only instrumentation in a new investigation script or a
   carefully scoped local patch.
2. Intercept or log the final provider payload Pi sends for OpenAI models.
3. Verify that every OpenAI provider request includes the expected
   `prompt_cache_key`.
4. Verify the reasoning field shape:
   - omitted/off-as-omitted: no `reasoning` field unless model defaults require
     one
   - explicit supported effort: `reasoning.effort = <level>`
   - unsupported effort: rejected before provider or provider rejects clearly
5. Do not commit temporary instrumentation unless it is intentionally structured
   as an investigation tool.

### Approach B: End-To-End Router Calls

Best for confirming behavior without relying on internals.

1. Start the local routing/backend path the same way current development uses it.
2. Create/use a local router with the candidate OpenAI models and provider keys.
3. Send repeated requests through the real router endpoint.
4. Capture:
   - response header `X-Dari-Conversation-Id`
   - selected model
   - provider usage fields
   - routing report/ingest payload if available locally
   - any `cached_tokens`/usage details returned by Pi
5. Ensure repeated calls reuse the same conversation id when testing a sequence.
6. Compare cached-token behavior to the direct-provider findings.

## Data To Record

For every call, save JSONL rows with at least:

- `run_id`
- `model_id`
- `selected_model`
- `native_model`
- `sequence_name`
- `sequence_step`
- `variant`
- `conversation_id`
- `session_id_observed` if available
- `cache_key_observed` if final provider payload is instrumented
- `reasoning_payload_observed`
- `status`
- `error`
- `input_tokens`
- `cached_tokens`
- `output_tokens`
- `reasoning_tokens`
- `raw_usage`
- `transport`: `router_pi_path`

Also save a summary markdown with a model-by-model verdict and a comparison
against the direct-provider findings.

## Things To Watch

- Streaming may hide or transform usage differently from non-streaming. Test the
  same path the router actually uses for the target client.
- The selector call may also use Pi/session id. Separate selector usage from the
  final selected-provider usage.
- If the router creates a fresh `conversationId` every request, cache reuse will
  not match the intended multi-turn sequence. Make sure the route is exercising
  prefix-hit/conversation reuse, or explicitly document that it is not.
- Do not infer failure from one OpenAI miss. OpenAI prompt caching is best-effort.
  Look for repeated same-sequence behavior.
- If testing `gpt-5.5-pro`, a no-cache result is plausible based on the direct
  probe. The important question is whether the router/Pi path differs.

## Expected Output

Create:

```text
dari-routing-backend/investigations/router-path-cache-validation-2026-07-07/
  README.md
  findings.md
  <scripts used>
  results/
    <run-id>.jsonl
    <run-id>-summary.json
```

The final `findings.md` should answer:

1. Did router/Pi send OpenAI `prompt_cache_key` or an equivalent cache key?
2. Was the key stable across repeated turns?
3. Did cached-token telemetry match the direct-provider investigation?
4. Did reasoning payload mapping match the direct-provider investigation?
5. Should the estimator/cache-graph conclusions change?

