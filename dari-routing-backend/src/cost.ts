// Routing cost estimation for the SLM selector. See ./cost.md for a detailed
// explanation of the OpenAI, Anthropic, and Fireworks cache/cost heuristics,
// the fixed-turn projection, edge cases, and modeling caveats.
import { nativeModelId, providerForModel } from "./model";
import { reasoningCacheScope } from "./model_runtime_overrides";
import {
  FIXED_TURN_CACHE_HIT_PROBABILITY,
  FIXED_TURN_COST_PROJECTED_TURNS,
  FIXED_TURN_OUTPUT_TOKENS_BY_REASONING,
  type FixedTurnCacheProvider,
} from "./fixed_turn_cost_config";
import type {
  CandidateCostEstimate,
  ChainHits,
  FixedTurnCostEstimate,
  PrefixHit,
  ReasoningEffort,
  ResolvedRouterPrefixHit,
} from "./types";

// Anthropic checks 20 positions per breakpoint, counting the breakpoint
// itself as the first — so an old cached breakpoint hits only when at most
// 19 content blocks were appended after it (docs: an entry exactly 20 back
// misses). These are routing estimates, never billing.
export const ANTHROPIC_LOOKBACK_BLOCKS = 19;
export const CROSS_TOKENIZER_RATIO = 1.1;
export const CHARS_PER_TOKEN = 4;
export const OPENAI_MIN_CACHE_TOKENS = 1024;
export const OPENAI_CACHE_INCREMENT_TOKENS = 128;
const MTOK = 1_000_000;

export type ModelPricing = {
  input: number;
  output: number;
  cacheRead: number;
  cacheWrite: number;
};

// A model missing from the resolved catalog must surface as null (pricing
// unknown), never as $0.
export type PricingLookup = (model: string) => ModelPricing | null;

// perModel/perModelBuckets key on raw model-id strings deliberately:
// entry.model is a verbatim copy of the router's enabled_models entry that
// served the turn, and candidate lookups use members of the same list, so
// both sides are byte-identical by construction. Canonicalizing here could
// merge two distinct custom model ids differing only in provider-prefix case
// and cross-contaminate their warm prefixes (an unsafe over-claim), whereas
// raw keying can at worst under-claim warmth if an id is ever re-spelled
// mid-conversation.
export function deriveChainHits(
  chain: string[],
  hits: ResolvedRouterPrefixHit[] | undefined
): ChainHits {
  const depthByHash = new Map(chain.map((hash, index) => [hash, index + 1]));
  let deepest: PrefixHit | undefined;
  const perModel = new Map<string, PrefixHit>();
  const perModelBuckets = new Map<string, Map<string | null, PrefixHit>>();
  for (const entry of hits ?? []) {
    const depth = depthByHash.get(entry.hash);
    if (depth === undefined) continue;
    const hit: PrefixHit = { entry, depth };
    if (!deepest || depth > deepest.depth) deepest = hit;
    const existing = perModel.get(entry.model);
    if (!existing || depth > existing.depth) perModel.set(entry.model, hit);
    const bucket = entry.reasoning_bucket ?? null;
    let byBucket = perModelBuckets.get(entry.model);
    if (!byBucket) {
      byBucket = new Map();
      perModelBuckets.set(entry.model, byBucket);
    }
    const existingBucketHit = byBucket.get(bucket);
    if (!existingBucketHit || depth > existingBucketHit.depth) byBucket.set(bucket, hit);
  }
  return { deepest, perModel, perModelBuckets };
}

// The warm-prefix hit a candidate can actually re-read, given how its
// provider scopes cache identity across reasoning payloads. Shared-scope
// providers reuse one partition regardless of effort; effort-keyed providers
// only re-read the partition warmed under the same effective effort, so the
// hit must come from the matching bucket. Entries written before buckets
// existed (null) are accepted for any effort so a rollout never estimates a
// genuinely warm prefix as cold.
export function selectPrefixHit(
  hits: ChainHits,
  model: string,
  reasoningBucket: string
): PrefixHit | undefined {
  if (reasoningCacheScope(model) === "shared") return hits.perModel.get(model);
  const byBucket = hits.perModelBuckets.get(model);
  if (!byBucket) return undefined;
  const matched = byBucket.get(reasoningBucket);
  const legacy = byBucket.get(null);
  if (matched) return matched;
  return legacy;
}

// providerForModel() lowercases the provider prefix, so family checks must
// compare case-insensitively too — a mixed-case id (e.g. "Anthropic/x")
// routes as anthropic and must cost-estimate as anthropic. Unlike
// providerForModel this never throws; malformed ids classify as no family.
function providerPrefix(model: string): string {
  const slash = model.indexOf("/");
  return slash <= 0 ? "" : model.slice(0, slash).toLowerCase();
}

// Explicit cache_control breakpoints (and their write premium) apply to
// direct Anthropic models.
export function isAnthropicFamily(model: string): boolean {
  return providerPrefix(model) === "anthropic";
}

export function isOpenAiFamily(model: string): boolean {
  return providerPrefix(model) === "openai";
}

function isFireworksFamily(model: string): boolean {
  return providerPrefix(model) === "fireworks";
}

export function openAiCachedPrefixTokens(promptTokens: number): number {
  if (promptTokens < OPENAI_MIN_CACHE_TOKENS) return 0;
  const extra = promptTokens - OPENAI_MIN_CACHE_TOKENS;
  return (
    OPENAI_MIN_CACHE_TOKENS +
    Math.floor(extra / OPENAI_CACHE_INCREMENT_TOKENS) * OPENAI_CACHE_INCREMENT_TOKENS
  );
}

// Anthropic cache minimums vary by model family. Keep this routing-side
// estimate conservative for known higher-minimum models; unknown future
// direct Anthropic models fall back to the common 1024-token threshold.
export function anthropicMinCacheTokens(model: string): number {
  if (!isAnthropicFamily(model)) return OPENAI_MIN_CACHE_TOKENS;
  const native = nativeModelId(model)
    .toLowerCase()
    .replace(/(?<=\d)\.(?=\d)/g, "-");

  if (
    native.includes("mythos-preview") ||
    native.includes("mythos-5-preview") ||
    native.includes("opus-4-7") ||
    native.includes("haiku-3-5") ||
    native.includes("3-5-haiku")
  ) {
    return 2048;
  }
  if (
    native.includes("opus-4-6") ||
    native.includes("opus-4-5") ||
    native.includes("haiku-4-5")
  ) {
    return 4096;
  }
  if (
    native.includes("fable-5") ||
    (native.includes("mythos-5") && !native.includes("preview"))
  ) {
    return 512;
  }
  return OPENAI_MIN_CACHE_TOKENS;
}

function tokenizerFamily(model: string): string {
  const provider = providerForModel(model);
  if (provider === "fireworks") {
    const native = nativeModelId(model).toLowerCase();
    const accountPrefix = "accounts/fireworks/models/";
    const modelFamily = native.startsWith(accountPrefix)
      ? native.slice(accountPrefix.length)
      : native;
    const slash = modelFamily.indexOf("/");
    return `${provider}/${slash === -1 ? modelFamily : modelFamily.slice(0, slash)}`;
  }
  return provider;
}

export function estimateCandidateCosts(args: {
  candidates: string[];
  hits: ChainHits;
  incomingBlockCount: number;
  newTailChars: number;
  toolChoiceFp: string;
  responseFormatFp: string;
  pricing: PricingLookup;
  reasoningEffortByModel: ReadonlyMap<string, ReasoningEffort | undefined>;
}): CandidateCostEstimate[] {
  const deepest = args.hits.deepest;
  const newTokens = Math.ceil(args.newTailChars / CHARS_PER_TOKEN);

  return args.candidates.map((model) => {
    const price = args.pricing(model);
    const anthropicStyle = isAnthropicFamily(model);
    const openAiStyle = isOpenAiFamily(model);
    const reasoningEffort = fixedTurnReasoningEffort(model, args.reasoningEffortByModel);

    let estPrompt = newTokens;
    if (deepest) {
      const knownTokens = deepest.entry.prompt_tokens;
      const sameTokenizer = tokenizerFamily(model) === tokenizerFamily(deepest.entry.model);
      estPrompt = (sameTokenizer ? knownTokens : Math.round(knownTokens * CROSS_TOKENIZER_RATIO)) + newTokens;
    }

    const hit = selectPrefixHit(args.hits, model, reasoningEffort);
    let warmTokens = 0;
    if (hit) {
      // tool_choice flips bust Anthropic's message cache but not automatic
      // vendor caches; response_format schemas are prompt content everywhere.
      const fingerprintsMatch = anthropicStyle
        ? hit.entry.tool_choice_fp === args.toolChoiceFp &&
          hit.entry.response_format_fp === args.responseFormatFp
        : hit.entry.response_format_fp === args.responseFormatFp;
      const withinLookback =
        !anthropicStyle ||
        args.incomingBlockCount - hit.entry.block_depth <= ANTHROPIC_LOOKBACK_BLOCKS;
      // Provider minimums apply to the cached prefix being re-read — this
      // candidate's own hit, counted by its own provider — not to the global
      // prompt estimate (which may anchor on another provider's deeper entry).
      const meetsMinimum =
        hit.entry.prompt_tokens >= providerMinCacheTokens(model);
      if (fingerprintsMatch && withinLookback && meetsMinimum) {
        warmTokens = openAiStyle
          ? openAiCachedPrefixTokens(hit.entry.prompt_tokens)
          : hit.entry.prompt_tokens;
      }
    }
    // Cross-tokenizer switch-backs can make the deepest global estimate
    // smaller than this candidate's own provider-counted warm prefix. The
    // tail after the deepest hit is fresh for every provider, so keep it
    // billable when clamping the prompt estimate above the warm prefix.
    estPrompt = Math.max(estPrompt, warmTokens + newTokens);

    let estCost: number | null = null;
    if (price) {
      const remainder = Math.max(0, estPrompt - warmTokens);
      const canWriteAnthropicCache =
        anthropicStyle && estPrompt >= anthropicMinCacheTokens(model);
      const remainderRate = canWriteAnthropicCache ? price.cacheWrite : price.input;
      estCost = (warmTokens * price.cacheRead + remainder * remainderRate) / 1_000_000;
    }

    return {
      model,
      cache_state: warmTokens > 0 ? "warm" : "cold",
      warm_tokens: warmTokens,
      est_prompt_tokens: estPrompt,
      est_input_cost_usd: estCost,
      output_cost_per_mtok: price?.output ?? null,
      pricing_known: price !== null,
      fixed_turn_cost_estimate: price
        ? fixedTurnCostEstimate({
            model,
            price,
            estPromptTokens: estPrompt,
            warmTokens,
            reasoningEffort,
          })
        : null,
    } satisfies CandidateCostEstimate;
  });
}

function providerMinCacheTokens(model: string): number {
  if (isAnthropicFamily(model)) return anthropicMinCacheTokens(model);
  if (isFireworksFamily(model)) return 0;
  return OPENAI_MIN_CACHE_TOKENS;
}

function fixedTurnReasoningEffort(
  model: string,
  effectiveByModel: ReadonlyMap<string, ReasoningEffort | undefined>
): ReasoningEffort {
  if (!effectiveByModel.has(model)) {
    throw new Error(`missing metadata-derived reasoning effort for ${model}`);
  }
  return effectiveByModel.get(model) ?? "off";
}

function fixedTurnCostEstimate(args: {
  model: string;
  price: ModelPricing;
  estPromptTokens: number;
  warmTokens: number;
  reasoningEffort: ReasoningEffort;
}): FixedTurnCostEstimate | null {
  const provider = fixedTurnCacheProvider(args.model);
  if (!provider) return null;

  const projectedTurns = FIXED_TURN_COST_PROJECTED_TURNS;
  const outputTokens = FIXED_TURN_OUTPUT_TOKENS_BY_REASONING[args.reasoningEffort];
  let totalCost = 0;

  for (let turn = 1; turn <= projectedTurns; turn += 1) {
    const inputTokens = args.estPromptTokens + (turn - 1) * outputTokens;
    if (turn === 1) {
      totalCost += deterministicTurnCost({
        model: args.model,
        provider,
        price: args.price,
        inputTokens,
        cachedTokens: args.warmTokens,
        outputTokens,
        hit: args.warmTokens > 0,
      });
      continue;
    }

    // Mirrors cache-graphing/tool/src/core/calculator.ts:
    // later requests can only read prefixes that appeared in prior request
    // inputs. The immediately previous output is fresh on the next request.
    const reusablePrefix = args.estPromptTokens + (turn - 2) * outputTokens;
    const cacheableTokens = providerCacheableTokens(args.model, provider, reusablePrefix);
    if (cacheableTokens <= 0) {
      totalCost += deterministicTurnCost({
        model: args.model,
        provider,
        price: args.price,
        inputTokens,
        cachedTokens: 0,
        outputTokens,
        hit: false,
      });
      continue;
    }

    const hitCost = deterministicTurnCost({
      model: args.model,
      provider,
      price: args.price,
      inputTokens,
      cachedTokens: cacheableTokens,
      outputTokens,
      hit: true,
    });
    const missCost = deterministicTurnCost({
      model: args.model,
      provider,
      price: args.price,
      inputTokens,
      cachedTokens: 0,
      outputTokens,
      hit: false,
    });
    const hitProbability = FIXED_TURN_CACHE_HIT_PROBABILITY[provider];
    totalCost += hitCost * hitProbability + missCost * (1 - hitProbability);
  }

  return {
    projected_turns: projectedTurns,
    output_tokens_per_turn: outputTokens,
    assumed_reasoning_effort: args.reasoningEffort,
    total_cost_usd: totalCost,
  };
}

function fixedTurnCacheProvider(model: string): FixedTurnCacheProvider | null {
  if (isOpenAiFamily(model)) return "openai";
  if (isAnthropicFamily(model)) return "anthropic";
  if (isFireworksFamily(model)) return "fireworks";
  return null;
}

function providerCacheableTokens(
  model: string,
  provider: FixedTurnCacheProvider,
  prefixTokens: number
): number {
  if (prefixTokens <= 0) return 0;
  if (provider === "openai") return openAiCachedPrefixTokens(prefixTokens);
  if (provider === "anthropic") {
    return prefixTokens >= anthropicMinCacheTokens(model) ? Math.floor(prefixTokens) : 0;
  }
  return Math.floor(prefixTokens);
}

function deterministicTurnCost(args: {
  model: string;
  provider: FixedTurnCacheProvider;
  price: ModelPricing;
  inputTokens: number;
  cachedTokens: number;
  outputTokens: number;
  hit: boolean;
}): number {
  const inputTokens = Math.max(0, Math.floor(args.inputTokens));
  const cachedTokens = Math.min(Math.max(0, Math.floor(args.cachedTokens)), inputTokens);
  const outputCost = (Math.max(0, Math.floor(args.outputTokens)) * args.price.output) / MTOK;

  if (args.provider === "anthropic") {
    const cacheWriteTokens =
      args.hit && cachedTokens > 0
        ? Math.max(0, inputTokens - cachedTokens)
        : inputTokens >= anthropicMinCacheTokens(args.model)
          ? inputTokens
          : 0;
    const uncachedInputTokens = cachedTokens > 0 || cacheWriteTokens > 0 ? 0 : inputTokens;
    return (
      (cachedTokens * args.price.cacheRead) / MTOK +
      (cacheWriteTokens * args.price.cacheWrite) / MTOK +
      (uncachedInputTokens * args.price.input) / MTOK +
      outputCost
    );
  }

  const uncachedInputTokens = Math.max(0, inputTokens - cachedTokens);
  return (
    (cachedTokens * args.price.cacheRead) / MTOK +
    (uncachedInputTokens * args.price.input) / MTOK +
    outputCost
  );
}
