import { randomUUID } from "node:crypto";

import { resolveReasoningCompatibleCandidates } from "./compatibility";
import {
  conversationBlockCount,
  conversationMessages,
  optionsFingerprints,
  prefixChain,
} from "./fingerprint";
import {
  deriveChainHits,
  estimateCandidateCosts,
  type PricingLookup,
} from "./cost";
import { pricingLookupForRouter } from "./pricing";
import { modelMetadataLookup } from "../providers/pi";
import {
  MIN_SWITCH_SAVINGS_RATIO,
  pruneSwitchCandidates,
  type CandidatePruningAudit,
} from "../pruning/candidate_pruning";
import { validateRoutingRequest } from "../strategies/routing";
import type {
  CandidateCostEstimate,
  ChainHits,
  ChatCompletionRequest,
  PreviousDecision,
  ReasoningEffort,
  ResolvedRouter,
  RoutingStrategy,
} from "../types";

export type PrefixContext = {
  chain: string[];
  fingerprints: { tool_choice_fp: string; response_format_fp: string };
};

export type RoutingContext = {
  blockDepth: number;
  hits: ChainHits;
  reportingCostEstimates: CandidateCostEstimate[];
  previousDecision?: PreviousDecision;
  pricing: PricingLookup | null;
  conversationId: string;
  zdr: boolean;
  strategy: RoutingStrategy;
  candidateModels: string[];
  costEstimates: CandidateCostEstimate[];
  pruning: CandidatePruningAudit | null;
  reasoningEffortByModel: ReadonlyMap<string, ReasoningEffort | undefined>;
};

// Fingerprinting must never fail a request; degrade to no tracking.
export function derivePrefixContext(
  routerId: string,
  payload: ChatCompletionRequest,
): PrefixContext {
  let chain: string[] = [];
  let fingerprints = { tool_choice_fp: "", response_format_fp: "" };
  try {
    chain = prefixChain(routerId, payload);
    fingerprints = optionsFingerprints(payload);
  } catch (error) {
    console.error("prefix fingerprinting failed", error);
  }
  return { chain, fingerprints };
}

export async function buildRoutingContext(args: {
  payload: ChatCompletionRequest;
  credentials: ResolvedRouter;
  prefix: PrefixContext;
}): Promise<RoutingContext> {
  const configuredCandidateModels = validateRoutingRequest(
    args.payload,
    args.credentials.enabled_models,
  );
  const compatibleCandidates = resolveReasoningCompatibleCandidates({
    request: args.payload,
    candidateModels: configuredCandidateModels,
    metadataLookup: await modelMetadataLookup(args.credentials.model_configs),
    defaultReasoningEffort: args.credentials.default_reasoning_effort,
    modelThinkingLevels: args.credentials.model_thinking_levels,
  });
  const candidateModels = compatibleCandidates.candidateModels;
  const reasoningEffortByModel = compatibleCandidates.reasoningEffortByModel;
  const zdr = args.credentials.zdr === true;
  const strategy = routingStrategy(args.credentials);
  const cost = buildRoutingCostContext({
    payload: args.payload,
    chain: args.prefix.chain,
    fingerprints: args.prefix.fingerprints,
    credentials: args.credentials,
    candidateModels,
    zdr,
    reasoningEffortByModel,
  });

  // Remove fake-cheap switch candidates before the SLM selector ever sees
  // them; custom routers prune in the custom rules resolver; heuristic
  // scoring is already cache-aware.
  const pruning =
    strategy === "slm"
      ? pruneSwitchCandidates({
          candidateModels,
          costEstimates: cost.costEstimates,
          previousDecision: cost.previousDecision,
          minSwitchSavingsRatio: MIN_SWITCH_SAVINGS_RATIO,
        })
      : null;

  return {
    ...cost,
    zdr,
    strategy,
    candidateModels: pruning?.candidateModels ?? candidateModels,
    costEstimates: pruning?.costEstimates ?? cost.costEstimates,
    reportingCostEstimates: cost.costEstimates,
    pruning: pruning?.audit ?? null,
    reasoningEffortByModel,
  };
}

function routingStrategy(credentials: ResolvedRouter): RoutingStrategy {
  return credentials.routing_strategy === "heuristic" || credentials.routing_strategy === "custom"
    ? credentials.routing_strategy
    : "slm";
}

type RoutingCostContext = {
  blockDepth: number;
  hits: ChainHits;
  costEstimates: CandidateCostEstimate[];
  previousDecision?: PreviousDecision;
  pricing: PricingLookup | null;
  conversationId: string;
};

// Hit derivation and cost estimation degrade to cold/no estimates on any
// error; they must never fail the request.
function buildRoutingCostContext(args: {
  payload: ChatCompletionRequest;
  chain: string[];
  fingerprints: { tool_choice_fp: string; response_format_fp: string };
  credentials: ResolvedRouter;
  candidateModels: string[];
  zdr: boolean;
  reasoningEffortByModel: ReadonlyMap<string, ReasoningEffort | undefined>;
}): RoutingCostContext {
  const blockDepth = conversationBlockCount(args.payload);
  let hits: ChainHits = { perModel: new Map(), perModelBuckets: new Map() };
  let costEstimates: CandidateCostEstimate[] = [];
  let previousDecision: PreviousDecision | undefined;
  let pricing: PricingLookup | null = null;
  let conversationId: string = randomUUID();
  try {
    hits = deriveChainHits(args.chain, args.credentials.prefix_hits);
    if (hits.deepest) {
      conversationId = hits.deepest.entry.conversation_id;
      const storedNextModel = hits.deepest.entry.next_model;
      const useStoredNextModel = Boolean(
        storedNextModel && args.candidateModels.includes(storedNextModel),
      );
      const previousModel =
        useStoredNextModel && storedNextModel
          ? storedNextModel
          : hits.deepest.entry.model;
      if (args.candidateModels.includes(previousModel)) {
        previousDecision = {
          model: previousModel,
          // Stored reasons can paraphrase user content. The backend already
          // serves NULL reasons for ZDR routers; this guards the same
          // invariant runtime-side. A reason written for a now-unavailable
          // next model does not describe the serving-model fallback.
          reason:
            args.zdr || (storedNextModel && !useStoredNextModel)
              ? ""
              : (hits.deepest.entry.reason ?? ""),
        };
      }
    }
    pricing = pricingLookupForRouter(args.credentials);
    const conversation = conversationMessages(args.payload);
    // Cold starts (no hit) deliberately include system messages in the
    // tail: the provider charges for them, and warm estimates only omit
    // them because they are already inside the hit's provider-counted
    // prompt_tokens.
    const newTail = hits.deepest
      ? conversation.slice(hits.deepest.depth)
      : args.payload.messages ?? [];
    costEstimates = estimateCandidateCosts({
      candidates: args.candidateModels,
      hits,
      incomingBlockCount: blockDepth,
      newTailChars: JSON.stringify(newTail).length,
      toolChoiceFp: args.fingerprints.tool_choice_fp,
      responseFormatFp: args.fingerprints.response_format_fp,
      pricing,
      reasoningEffortByModel: args.reasoningEffortByModel,
    });
  } catch (error) {
    console.error("cache cost estimation failed", error);
  }
  return { blockDepth, hits, costEstimates, previousDecision, pricing, conversationId };
}
