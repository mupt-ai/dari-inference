import { nativeModelId, providerForModel } from "./model";
import {
  FIXED_TURN_CACHE_HIT_PROBABILITY,
  FIXED_TURN_COST_PROJECTED_TURNS,
  FIXED_TURN_OUTPUT_TOKENS_BY_REASONING,
  type FixedTurnCacheProvider,
} from "./fixed_turn_cost_config";
import { DEFAULT_REQUIRED_REASONING, REASONING_REQUIRED_MODELS } from "./reasoning";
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

// Registry-only lookup; a model missing from the pi-ai registry must surface
// as null (pricing unknown), never as $0.
export type PricingLookup = (model: string) => ModelPricing | null;

export function deriveChainHits(
  chain: string[],
  hits: ResolvedRouterPrefixHit[] | undefined
): ChainHits {
  const depthByHash = new Map(chain.map((hash, index) => [hash, index + 1]));
  let deepest: PrefixHit | undefined;
  const perModel = new Map<string, PrefixHit>();
  for (const entry of hits ?? []) {
    const depth = depthByHash.get(entry.hash);
    if (depth === undefined) continue;
    const hit: PrefixHit = { entry, depth };
    if (!deepest || depth > deepest.depth) deepest = hit;
    const existing = perModel.get(entry.model);
    if (!existing || depth > existing.depth) perModel.set(entry.model, hit);
  }
  return { deepest, perModel };
}

// Explicit cache_control breakpoints (and their write premium) apply to
// direct Anthropic models.
export function isAnthropicFamily(model: string): boolean {
  return model.startsWith("anthropic/");
}

export function isOpenAiFamily(model: string): boolean {
  return model.startsWith("openai/");
}

function isFireworksFamily(model: string): boolean {
  return model.startsWith("fireworks/");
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
  if (isFireworksFamily(model)) return "fireworks";
  const provider = providerForModel(model);
  if (provider === "baseten") {
    const native = nativeModelId(model);
    const slash = native.indexOf("/");
    return slash === -1 ? native : native.slice(0, slash);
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
  requestedReasoningEffort?: ReasoningEffort;
  reasoningEffortByModel?: ReadonlyMap<string, ReasoningEffort | undefined>;
}): CandidateCostEstimate[] {
  const deepest = args.hits.deepest;
  const newTokens = Math.ceil(args.newTailChars / CHARS_PER_TOKEN);

  return args.candidates.map((model) => {
    const price = args.pricing(model);
    const anthropicStyle = isAnthropicFamily(model);
    const openAiStyle = isOpenAiFamily(model);
    const reasoningEffort = fixedTurnReasoningEffort(
      model,
      args.requestedReasoningEffort,
      args.reasoningEffortByModel
    );

    let estPrompt = newTokens;
    if (deepest) {
      const knownTokens = deepest.entry.prompt_tokens;
      const sameTokenizer = tokenizerFamily(model) === tokenizerFamily(deepest.entry.model);
      estPrompt = (sameTokenizer ? knownTokens : Math.round(knownTokens * CROSS_TOKENIZER_RATIO)) + newTokens;
    }

    const hit = args.hits.perModel.get(model);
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
  requested: ReasoningEffort | undefined,
  effectiveByModel?: ReadonlyMap<string, ReasoningEffort | undefined>
): ReasoningEffort {
  if (effectiveByModel?.has(model)) return effectiveByModel.get(model) ?? "off";
  if (requested === "off" && REASONING_REQUIRED_MODELS.has(model)) {
    return DEFAULT_REQUIRED_REASONING;
  }
  if (requested !== undefined) return requested;
  if (REASONING_REQUIRED_MODELS.has(model)) return DEFAULT_REQUIRED_REASONING;
  if (isOpenAiDefaultReasoningModel(model)) return DEFAULT_REQUIRED_REASONING;
  return "off";
}

function isOpenAiDefaultReasoningModel(model: string): boolean {
  if (!isOpenAiFamily(model)) return false;
  const native = model.slice("openai/".length).toLowerCase();
  return (
    native.includes("gpt-5") ||
    native.startsWith("o1") ||
    native.startsWith("o3") ||
    native.startsWith("o4")
  );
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
