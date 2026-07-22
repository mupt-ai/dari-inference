// Deterministic route preparation and finalization. These compositions call
// the same phase functions Dari's hosted runtime executes; hosts with
// interleaved effects (speculative execution, telemetry) may call the phases
// directly instead.

import { resolveCompatibleCandidates, type CandidateMetadataLookup } from "./compatibility.js";
import { conversationBlockCount, conversationMessages } from "./fingerprint.js";
import {
  deriveModelChainHits,
  estimateCandidateCosts,
  selectPromptAnchor,
  type PricingLookup,
} from "./cost.js";
import type { ReasoningCacheScopeLookup } from "./cache_scope.js";
import { RouterCoreError } from "./errors.js";
import { compatiblePreviousDecision, previousDecisionFromHit } from "./previous_decision.js";
import {
  resolveStrategyCandidates,
  type StrategyCandidateResolution,
} from "./candidate_resolution.js";
import { selectorSafeMessages } from "./selector_input.js";
import { buildSizedSelectorRequest, type BuiltSelectorRequest } from "./selector_request.js";
import { parseSelectorDecision, validateSelectorDecisions } from "./selector_parse.js";
import { routingCandidateKey } from "./types.js";
import type {
  CandidateCostEstimate,
  ChainHits,
  ChatCompletionRequest,
  ChatMessage,
  CustomRouterConfig,
  HardCapability,
  PreviousDecision,
  ReasoningEffort,
  RouterEval,
  RouterModelPrice,
  RouterPrefixHit,
  RoutingDecision,
  RoutingStrategy,
} from "./types.js";

export type RoutePreparationWarning = {
  phase: "cost_estimation";
  error: unknown;
};

export type CandidatePreparationInput = {
  candidateModels: string[];
  metadataLookup: CandidateMetadataLookup;
  requiredCapabilities: readonly HardCapability[];
  requestedReasoningEffort?: ReasoningEffort;
  thinkingEnabled?: boolean;
  toolChoice?: unknown;
  modelThinkingLevels?: Readonly<Record<string, ReasoningEffort[]>>;
  strategy: RoutingStrategy;
  customConfig?: CustomRouterConfig | null;
  modelPrices?: Record<string, RouterModelPrice>;
  pricing: PricingLookup;
  averageOutputTokensByModel?: Readonly<
    Record<string, Partial<Record<ReasoningEffort, number>> | null>
  >;
  // Full request message list, system messages included.
  messages: ChatMessage[];
  // Per-candidate-model prefix-hash chains for the incoming conversation, as
  // computed by the host's fingerprinting (see fingerprint.ts / prefixChain).
  chainsByModel: ReadonlyMap<string, string[]>;
  // Hosts with a richer canonical interaction representation can provide an
  // exact provider-visible tail size for each prefix hash in that model's
  // chain. Cross-model anchors are projected onto the candidate's hash at the
  // matched depth so provider-specific item indexes never cross models. When
  // absent, the core falls back to message-depth slicing.
  tailCharsByHashByModel?: ReadonlyMap<
    string,
    ReadonlyMap<string, number>
  >;
  // Warm-prefix entries resolved by the host's prefix-hit storage.
  prefixHits?: RouterPrefixHit[];
  toolChoiceFp: string;
  responseFormatFp: string;
  previousDecision?: PreviousDecision;
  // Zero data retention: blanks stored decision reasons recovered from
  // prefix-hit state.
  zdr?: boolean;
  cacheScope?: ReasoningCacheScopeLookup;
};

export type CandidatePreparation = {
  blockDepth: number;
  hits: ChainHits;
  // Conversation id recovered from the deepest warm-prefix hit; null for a
  // fresh conversation (hosts typically substitute a new random id).
  conversationId: string | null;
  previousDecision?: PreviousDecision;
  // Pre-strategy estimates for every compatible candidate, kept for
  // reporting/audit even when pruning later narrows the candidate set.
  costEstimates: CandidateCostEstimate[];
  candidateResolution: StrategyCandidateResolution;
  warnings: RoutePreparationWarning[];
};

// Deterministic candidate preparation: eligibility, cache-aware cost
// estimates, previous-decision resolution, and strategy resolution/pruning.
// Cost estimation is best-effort: a failure there surfaces as a warning and
// leaves estimates empty rather than failing the route.
export function prepareCandidates(input: CandidatePreparationInput): CandidatePreparation {
  const compatible = resolveCompatibleCandidates({
    requiredCapabilities: input.requiredCapabilities,
    requestedReasoningEffort: input.requestedReasoningEffort,
    thinkingEnabled: input.thinkingEnabled,
    toolChoice: input.toolChoice,
    candidateModels: input.candidateModels,
    metadataLookup: input.metadataLookup,
    modelThinkingLevels: input.modelThinkingLevels,
  });
  const zdr = input.zdr === true;
  const blockDepth = conversationBlockCount({ messages: input.messages });
  const warnings: RoutePreparationWarning[] = [];

  let hits: ChainHits = { perModel: new Map(), perModelBuckets: new Map() };
  let costEstimates: CandidateCostEstimate[] = [];
  let previousDecision = compatiblePreviousDecision(
    input.previousDecision,
    compatible.candidates,
  );
  let conversationId: string | null = null;

  try {
    hits = deriveModelChainHits(input.chainsByModel, input.prefixHits);
    if (hits.deepest) {
      conversationId = hits.deepest.entry.conversation_id;
      previousDecision ??= previousDecisionFromHit(
        hits.deepest.entry,
        compatible.candidates,
        zdr,
      );
    }

    const conversation = conversationMessages({ messages: input.messages });
    const newTailCharsByCandidate = new Map(
      compatible.candidates.map((candidate) => {
        const anchor = selectPromptAnchor(
          hits,
          candidate.model,
          candidate.reasoningEffort,
          input.cacheScope,
        );
        const candidateAnchorHash = anchor
          ? input.chainsByModel.get(candidate.model)?.[anchor.depth - 1]
          : undefined;
        const exactTailChars = candidateAnchorHash
          ? input.tailCharsByHashByModel
              ?.get(candidate.model)
              ?.get(candidateAnchorHash)
          : undefined;
        const tail = anchor ? conversation.slice(anchor.depth) : input.messages;
        return [
          routingCandidateKey(candidate),
          exactTailChars ?? JSON.stringify(tail).length,
        ];
      }),
    );
    costEstimates = estimateCandidateCosts({
      candidates: compatible.candidates,
      hits,
      incomingBlockCount: blockDepth,
      newTailCharsByCandidate,
      toolChoiceFp: input.toolChoiceFp,
      responseFormatFp: input.responseFormatFp,
      pricing: input.pricing,
      averageOutputTokensByModel: input.averageOutputTokensByModel,
      cacheScope: input.cacheScope,
    });
  } catch (error) {
    warnings.push({ phase: "cost_estimation", error });
  }

  const candidateResolution = resolveStrategyCandidates({
    strategy: input.strategy,
    candidates: compatible.candidates,
    costEstimates,
    previousDecision,
    customConfig: input.customConfig,
    modelPrices: input.modelPrices ?? {},
  });

  return {
    blockDepth,
    hits,
    conversationId,
    ...(previousDecision !== undefined ? { previousDecision } : {}),
    costEstimates,
    candidateResolution,
    warnings,
  };
}

export type RouteFallbackConfig = {
  enabled: boolean;
  requiresDifferentProvider: boolean;
};

export type RouteInput = CandidatePreparationInput & {
  evals?: RouterEval[];
  selectorModel: string;
  // Selector context budget in characters (typically the selector model's
  // context window in tokens times CHARS_PER_TOKEN).
  selectorContextWindowChars: number;
  modelFallbackEnabled?: boolean;
  fallbackRequiresDifferentProvider?: boolean;
};

export type PreparedRoute = CandidatePreparation & {
  fallbackConfig: RouteFallbackConfig;
  // Null when the custom strategy is selected but no custom rule
  // configuration resolved; hosts surface their own error for that state.
  selectorPreparation: BuiltSelectorRequest | null;
};

export function prepareRoute(input: RouteInput): PreparedRoute {
  const preparation = prepareCandidates(input);
  const resolution = preparation.candidateResolution;
  const fallbackConfig: RouteFallbackConfig = {
    enabled: input.modelFallbackEnabled !== false,
    requiresDifferentProvider: input.fallbackRequiresDifferentProvider !== false,
  };
  const custom = resolution.strategy === "custom" ? resolution.custom : undefined;
  if (custom === null) {
    return { ...preparation, fallbackConfig, selectorPreparation: null };
  }
  const selectorPreparation = buildSizedSelectorRequest({
    candidates: resolution.candidates,
    evals: input.evals ?? [],
    ...(preparation.previousDecision !== undefined
      ? { previousDecision: preparation.previousDecision }
      : {}),
    costEstimates: resolution.costEstimates,
    ...(custom ? { customRules: custom.rules, defaultTarget: custom.defaultTarget } : {}),
    selectorModel: input.selectorModel,
    contextWindowChars: input.selectorContextWindowChars,
    messages: selectorSafeMessages(input.messages),
    modelFallbackEnabled: fallbackConfig.enabled,
    fallbackRequiresDifferentProvider: fallbackConfig.requiresDifferentProvider,
  });
  return { ...preparation, fallbackConfig, selectorPreparation };
}

export type RouteResult = {
  decision: RoutingDecision;
  fallbackDecision?: RoutingDecision;
  outputText: string;
};

// Parses and validates the selector's raw output against the prepared
// candidate set and fallback policy.
export function finalizeRoute(
  prepared: Pick<PreparedRoute, "candidateResolution" | "fallbackConfig">,
  selectorOutputText: string,
): RouteResult {
  const parsed = parseSelectorDecision(selectorOutputText);
  validateSelectorDecisions({
    decision: parsed.decision,
    ...(parsed.fallbackDecision !== undefined
      ? { fallbackDecision: parsed.fallbackDecision }
      : {}),
    candidates: prepared.candidateResolution.candidates,
    modelFallbackEnabled: prepared.fallbackConfig.enabled,
    fallbackRequiresDifferentProvider: prepared.fallbackConfig.requiresDifferentProvider,
  });
  return {
    decision: parsed.decision,
    ...(parsed.fallbackDecision !== undefined
      ? { fallbackDecision: parsed.fallbackDecision }
      : {}),
    outputText: selectorOutputText,
  };
}

// The only effect in the pipeline: executing the selector request against
// some model. Implementations receive a complete chat-completions-shaped
// request and return the model's raw output text. Credentials, transport,
// and retries are entirely the implementation's concern.
export type Selector = {
  select(request: ChatCompletionRequest): Promise<string>;
};

export async function route(
  input: RouteInput,
  selector: Selector,
): Promise<RouteResult & { prepared: PreparedRoute }> {
  const prepared = prepareRoute(input);
  if (prepared.selectorPreparation === null) {
    throw new RouterCoreError(
      "configuration",
      "Router custom rule configuration is missing.",
      "custom_config_missing",
    );
  }
  const outputText = await selector.select(prepared.selectorPreparation.selectorRequest);
  return { ...finalizeRoute(prepared, outputText), prepared };
}
