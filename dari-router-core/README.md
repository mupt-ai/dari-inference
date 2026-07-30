# @dari/router-core

`@dari/router-core` is the decision-making layer of [Dari](https://dari.dev)'s model router — the service that picks which LLM (and how much reasoning) should serve each request — packaged as a standalone TypeScript library. Given a conversation, a set of candidate models with their capabilities and prices, optional benchmark scorecards, and the current provider-cache state, it decides which model/thinking-level pairs are eligible, estimates what each would really cost with caching taken into account, prunes switches that only look cheap, and builds the exact request for a *selector* — a small, fast LLM that makes the final pick. It then parses and validates the selector's answer.

Everything except the selector call itself is deterministic, pure computation: no network access, no environment-variable lookup, no database, no credentials handling, no billing, and no telemetry inside this package. The selector call is the one effect, and you own it — each routed request costs one extra round-trip to a cheap model, which is the price of routing on conversation content rather than static rules. Everything the pipeline needs arrives as explicit typed input, and everything it produces — including a full audit of what was pruned and why — comes back as a plain value. This is the same implementation Dari's hosted router executes in production, not a simplified copy.

Throughout the package, "thinking level" and "reasoning effort" are the same concept (`off`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`); the selector-facing JSON uses `thinking_level`, the OpenAI-compatible request field is `reasoning_effort`.

## Quick start

The package is not yet published to a registry; it is consumed from this repository (a `file:` or workspace dependency pointing at the package directory — run `bun install && bun run build` inside it first). All input and output types ship as declarations in `dist/`, and every field below is documented on the `RouteInput` type.

```ts
import { prepareRoute, finalizeRoute } from "@dari/router-core";

const prepared = prepareRoute({
  candidateModels: ["openai/gpt-4.1-mini", "anthropic/claude-sonnet-4-6"],
  metadataLookup: (model) => capabilities[model], // CandidateModelMetadata per model
  requiredCapabilities: [],                       // e.g. ["image_input"]
  strategy: "slm",                                 // "slm" = selector picks freely;
                                                   // "custom" routes via user-authored rules
  pricing: (model) => prices[model] ?? null,      // ModelPricing in $/MTok incl. cache rates
  messages: conversation,                          // OpenAI chat-completions message array
  chainsByModel: new Map(),                        // prefix-hash chains (empty = fresh conversation)
  prefixHits: [],                                  // stored prefix entries from your storage
  nowMs: Date.now(),                               // request instant; warmth is measured from it
  toolChoiceFp: "",                                // request-option fingerprints; see
  responseFormatFp: "",                            //   "State between turns" below
  evals: scorecards,                               // RouterEval[]; optional benchmark evidence
  selectorModel: "openai/gpt-5.6-luna",
  selectorContextWindowChars: 400_000,
});

// The one effect: send prepared.selectorPreparation.selectorRequest to any
// OpenAI-compatible chat-completions endpoint using your own credentials.
// (selectorPreparation is null only when strategy is "custom" but no custom
// rule configuration was supplied.)
const outputText = await callYourSelector(prepared.selectorPreparation!.selectorRequest);

const { decision, fallbackDecision } = finalizeRoute(prepared, outputText);
// decision -> { selectedModel, reasoningEffort, reason }
// fallbackDecision -> the selector's next-best pick on a different model, for
// hosts that retry a failed provider call; absent when fallback is disabled.
```

A convenience `route(input, selector)` runs both phases around a `Selector` you supply — an object with a single `select(request)` method that returns the model's raw output text. Because credentials live inside your `Selector` implementation (or whatever code sends the request), the core never sees an API key.

A complete runnable example with a scripted selector — no network, no paid APIs — lives in [`examples/basic_route.ts`](examples/basic_route.ts) (`bun run example`).

## The pipeline

`prepareRoute` runs these deterministic phases in order; each is also exported on its own for hosts that need to interleave their own effects (Dari's hosted runtime does, to start the previous turn's model speculatively while the selector is still deciding):

1. **Eligibility** (`resolveCompatibleCandidates`) — expands candidate models into model/thinking-level pairs, honoring per-model enabled levels, an explicit client `reasoning_effort`, required capabilities (image input, structured output), and provider quirks such as Anthropic's incompatibility between forced tool choice and extended thinking.
2. **Cache state** (`deriveModelChainHits`) — matches your stored warm-prefix entries against per-model prefix-hash chains for the incoming conversation. Chains come from `prefixChain`/`headHash` in this package; storing and looking up hits is your side of the boundary (see "State between turns").
3. **Cost estimates** (`estimateCandidateCosts`) — per-pair input-cost and projected multi-turn cost estimates that model each provider's real cache behavior: OpenAI's 1024-token minimum and 128-token cache increments, Anthropic's per-model cache-write minimums and breakpoint lookback window, Fireworks' prefix caching with no minimum size, cross-tokenizer re-estimation when the warm prefix was written by a different tokenizer family, and separate cache partitions per reasoning effort where providers behave that way.
4. **Pruning** (`resolveStrategyCandidates`, `pruneSwitchCandidates`) — when the previous pair is still cache-warm, candidates that are only nominally cheaper get pruned: a cold start erases most of a small sticker-price saving. Every pruned pair is recorded in the returned audit with its projected cost and savings ratio, so the decision is fully explainable.
5. **Selector request** (`buildSizedSelectorRequest`) — serializes candidates, matched eval scores, cost estimates, the previous decision, and the conversation into a stable prompt for the selector model (stable bytes keep the selector's own prompt cache warm), front-trimming old messages to fit the context budget you pass in. Image bytes are replaced with placeholders before serialization.
6. **Finalize** (`finalizeRoute`) — parses the selector's JSON and validates it: the selection must be a real candidate pair, and when fallback is enabled (`modelFallbackEnabled`), the fallback must be an eligible pair on a distinct model — on a distinct provider too unless you pass `fallbackRequiresDifferentProvider: false`.

Failures carry a typed `RouterCoreError` with a `kind` (`invalid_request`, `selector_output`, or `configuration`) and a stable `code` (the throw sites in `compatibility.ts`, `selector_parse.ts`, and `selector_request.ts` enumerate them), so hosts can map them onto their own transport. Cost estimation specifically degrades instead of failing: if it throws, `prepareRoute` returns empty estimates plus a `warnings` entry and routing continues without cost evidence.

## State between turns

The cache-aware machinery is a loop: turn N's outcome is turn N+1's input. After serving a turn, a host persists a `RouterPrefixHit` — the served model, the prompt-token count and cache usage reported by the provider, the conversation's prefix hash (extend the chain over the assistant reply with `extendChain`), the effective reasoning effort, and the decision reason. On the next request it recomputes chains with `prefixChain`, looks up stored entries whose hashes appear in those chains, and passes them as `prefixHits` alongside the request instant as `nowMs`. Entries may be older than the provider cache they describe; the library splits them itself against `PREFIX_WARMTH_WINDOW_MS`, so a stale entry still recovers the conversation id and previous decision while contributing no warmth to any cost estimate. The `toolChoiceFp`/`responseFormatFp` inputs are fingerprints (from `optionsFingerprints`) of the request's `tool_choice` and `response_format`; they are stored alongside each hit so a mid-conversation flip of either knob downgrades warmth estimates instead of over-claiming. The previous decision also rides in this state — `prepareRoute` recovers it from the deepest hit automatically, or you can pass `previousDecision` explicitly. Passing empty chains, no hits, and empty fingerprints (as in the quick start) simply means every candidate is estimated cold, which is correct for a first turn.

## Cache assumptions and conservative unknowns

Cost estimates are routing evidence, never billing. Where provider behavior is unknown, the library errs toward under-claiming warmth: a model absent from the reasoning-cache-scope table is assumed to keep a separate cache partition per reasoning effort (the safe direction — it never prices a cold prefix as a cache read), unknown Anthropic models fall back to the common 1024-token cache minimum, and a model with no pricing entry surfaces as `pricing_known: false` rather than $0. Warm-prefix hits are only trusted for the exact model that wrote them; estimates for other models re-anchor on token counts with a cross-tokenizer ratio. The default per-model cache-scope table is exported (`DEFAULT_REASONING_CACHE_SCOPES`) and overridable via the `cacheScope` input.

## Eval scorecard matching

Evals are benchmark scorecards you supply (`RouterEval`: a name, score range, and per-model score rows) to give the selector evidence beyond price. For each candidate pair, an exact match — a score row whose `thinking_level` equals the pair's reasoning effort — wins over a generic row with no `thinking_level`; a generic row applies to any of the model's levels when no exact row exists. Scores for models (or levels) that are not current candidates are filtered out, and scorecards left with no matching rows are dropped entirely, so pruned models cannot leak back into the selector prompt as evidence.

Each surviving score also carries its standing on the card: `rank`/`rank_total` (competition ranking, best first) and `z_score`, both computed across **every** model on the scorecard before the filter to candidates. Normalizing against the candidates alone would make the numbers move with pruning — with two candidates a z-score is always ±1 whether they differ by one point or forty — so the selector would read ordering as if it carried magnitude. Anchoring to the full card keeps a score's meaning identical across requests, which also matters for policies trained on these inputs.

## Named candidates vs. anonymous actions

Two selector protocols ship in the package. The **named-candidate** protocol (`buildSizedSelectorRequest` / `parseSelectorDecision`) asks the selector to answer with `selected_model` and `reasoning_effort` verbatim; Dari uses it for custom routers backed by a general-purpose LLM selector. The **anonymous-action** protocol (`assignAnonymousActions`, `anonymizeSelectorInput`, `parseAnonymousActionSelection`) serves Dari's SLM routing strategy. It shuffles candidates into letter slots and strips every model-identifying field from the prompt, so the trained policy answers `{"action":"B"}` and cannot memorize model names or list positions during training. Its prompt is sectioned text rather than JSON: a benchmark glossary, one block per action holding that action's rank/z-score per benchmark and a single projected loop cost with its multiple of the cheapest action, then the previous action, then the conversation last so the shared prefix survives across turns. Shuffling uses an injected `rng`, so training harnesses control seeding and can reproduce recorded permutations exactly. The routing backend supplies the policy implementation; Dari's production policy is served from Modal, but Modal is deployment infrastructure rather than a separate routing protocol.

## What a host adds around this package

The library deliberately ends at the decision. A hosted router built on it — Dari's, or yours — supplies the rest: authenticating callers and resolving their router configuration, storing and looking up warm-prefix state between turns, holding provider and selector credentials, actually executing the chosen model (including fallback and retry behavior), metering and billing usage, and recording telemetry. Each of those enters the pipeline only as the explicit inputs described above, which is what keeps this core runnable, testable, and auditable on its own.

## Development

```bash
bun install
bun run typecheck
bun test
bun run build     # emits dist/ (JS + type declarations)
bun run example
```

The package is plain TypeScript with no runtime dependencies and runs under Node ≥ 20 and Bun.

## License

Apache-2.0. See [LICENSE](LICENSE).
