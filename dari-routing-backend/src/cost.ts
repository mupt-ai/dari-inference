import { nativeModelId, providerForModel } from "./model";
import type {
  CandidateCostEstimate,
  ChainHits,
  PrefixHit,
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
// Anthropic models whether direct or behind OpenRouter.
export function isAnthropicFamily(model: string): boolean {
  const provider = providerForModel(model);
  if (provider === "anthropic") return true;
  return provider === "openrouter" && nativeModelId(model).startsWith("anthropic/");
}

function tokenizerFamily(model: string): string {
  const provider = providerForModel(model);
  if (provider === "openrouter") {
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
}): CandidateCostEstimate[] {
  const deepest = args.hits.deepest;
  const newTokens = Math.ceil(args.newTailChars / CHARS_PER_TOKEN);

  return args.candidates.map((model) => {
    const price = args.pricing(model);
    const anthropicStyle = isAnthropicFamily(model);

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
      // OpenAI's 1024-token minimum applies to the cached prefix being
      // re-read — this candidate's own hit, counted by its own provider —
      // not to the global prompt estimate (which may anchor on another
      // provider's deeper entry).
      const meetsMinimum =
        anthropicStyle || hit.entry.prompt_tokens >= OPENAI_MIN_CACHE_TOKENS;
      if (fingerprintsMatch && withinLookback && meetsMinimum) {
        warmTokens = hit.entry.prompt_tokens;
      }
    }

    let estCost: number | null = null;
    if (price) {
      const remainder = Math.max(0, estPrompt - warmTokens);
      const remainderRate = anthropicStyle ? price.cacheWrite : price.input;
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
    } satisfies CandidateCostEstimate;
  });
}
