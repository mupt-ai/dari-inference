import { randomUUID } from "node:crypto";

import { requiredCapabilitiesFor } from "../interaction/capabilities";
import { providerIdentityFromModel } from "../interaction/provider_continuation_state";
import type { InteractionRequest, ProviderIdentity } from "../interaction/types";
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
import { resolveCompatibleCandidates } from "./compatibility";
import {
  deriveModelChainHits,
  estimateCandidateCosts,
  selectPromptAnchor,
  type PricingLookup,
} from "./cost";
import { conversationBlockCount, conversationMessages } from "./fingerprint";
import {
  interactionPrefixContext,
  interactionPrefixLookupHashes,
  type InteractionPrefixContext,
} from "./interaction_fingerprint";
import { pricingLookupForRouter } from "./pricing";

export type RoutingContext = {
  blockDepth: number;
  hits: ChainHits;
  reportingCostEstimates: CandidateCostEstimate[];
  previousDecision?: PreviousDecision;
  pricing: PricingLookup;
  conversationId: string;
  zdr: boolean;
  strategy: RoutingStrategy;
  candidateModels: string[];
  costEstimates: CandidateCostEstimate[];
  pruning: CandidatePruningAudit | null;
  reasoningEffortByModel: ReadonlyMap<string, ReasoningEffort | undefined>;
  prefix: InteractionPrefixContext;
};

// Router resolution only needs lookup hashes. Model-specific chains are
// derived after resolve, when the enabled providers and APIs are known.
export function derivePrefixLookupHashes(routerId: string, interaction: InteractionRequest): string[] {
  try {
    return interactionPrefixLookupHashes(routerId, interaction);
  } catch (error) {
    console.error("prefix fingerprinting failed", error);
    return [];
  }
}

export async function buildRoutingContext(args: {
  routerId: string;
  interaction: InteractionRequest;
  payload: ChatCompletionRequest;
  credentials: ResolvedRouter;
}): Promise<RoutingContext> {
  const configuredCandidateModels = validateRoutingRequest(
    args.payload,
    args.credentials.enabled_models,
  );
  const metadataLookup = await modelMetadataLookup(args.credentials.model_configs);
  const compatible = resolveCompatibleCandidates({
    request: args.interaction,
    requiredCapabilities: requiredCapabilitiesFor(args.interaction),
    candidateModels: configuredCandidateModels,
    metadataLookup,
    defaultReasoningEffort: args.credentials.default_reasoning_effort,
    modelThinkingLevels: args.credentials.model_thinking_levels,
  });
  const candidateModels = compatible.candidateModels;
  const prefix = derivePrefixContext({
    routerId: args.routerId,
    interaction: args.interaction,
    candidateModels: configuredCandidateModels,
    metadataLookup,
  });
  const zdr = args.credentials.zdr === true;
  const strategy = routingStrategy(args.credentials);
  const cost = buildRoutingCostContext({
    payload: args.payload,
    chainsByModel: prefix.chainByModel,
    fingerprints: prefix.fingerprints,
    credentials: args.credentials,
    candidateModels,
    zdr,
    reasoningEffortByModel: compatible.reasoningEffortByModel,
  });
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
    reasoningEffortByModel: compatible.reasoningEffortByModel,
    prefix,
  };
}

function derivePrefixContext(args: {
  routerId: string;
  interaction: InteractionRequest;
  candidateModels: string[];
  metadataLookup: Awaited<ReturnType<typeof modelMetadataLookup>>;
}): InteractionPrefixContext {
  try {
    const targets = new Map<string, ProviderIdentity>();
    for (const model of args.candidateModels) {
      targets.set(model, providerIdentityFromModel(args.metadataLookup(model).model));
    }
    return interactionPrefixContext(args.routerId, args.interaction, targets);
  } catch (error) {
    console.error("prefix fingerprinting failed", error);
    return {
      chainByModel: new Map(args.candidateModels.map((model) => [model, []])),
      targetByModel: new Map(),
      fingerprints: { tool_choice_fp: "", response_format_fp: "" },
    };
  }
}

function routingStrategy(credentials: ResolvedRouter): RoutingStrategy {
  return credentials.routing_strategy === "heuristic" || credentials.routing_strategy === "custom"
    ? credentials.routing_strategy
    : "slm";
}

function buildRoutingCostContext(args: {
  payload: ChatCompletionRequest;
  chainsByModel: ReadonlyMap<string, string[]>;
  fingerprints: { tool_choice_fp: string; response_format_fp: string };
  credentials: ResolvedRouter;
  candidateModels: string[];
  zdr: boolean;
  reasoningEffortByModel: ReadonlyMap<string, ReasoningEffort | undefined>;
}): {
  blockDepth: number;
  hits: ChainHits;
  costEstimates: CandidateCostEstimate[];
  previousDecision?: PreviousDecision;
  pricing: PricingLookup;
  conversationId: string;
} {
  const blockDepth = conversationBlockCount(args.payload);
  let hits: ChainHits = { perModel: new Map(), perModelBuckets: new Map() };
  let costEstimates: CandidateCostEstimate[] = [];
  let previousDecision: PreviousDecision | undefined;
  const pricing = pricingLookupForRouter(args.credentials);
  let conversationId: string = randomUUID();

  try {
    hits = deriveModelChainHits(args.chainsByModel, args.credentials.prefix_hits);
    if (hits.deepest) {
      conversationId = hits.deepest.entry.conversation_id;
      const storedNextModel = hits.deepest.entry.next_model;
      const canUseStoredNext = Boolean(
        storedNextModel && args.candidateModels.includes(storedNextModel),
      );
      const previousModel = canUseStoredNext && storedNextModel
        ? storedNextModel
        : hits.deepest.entry.model;
      if (args.candidateModels.includes(previousModel)) {
        previousDecision = {
          model: previousModel,
          reason:
            args.zdr || (storedNextModel && !canUseStoredNext)
              ? ""
              : (hits.deepest.entry.reason ?? ""),
        };
      }
    }

    const conversation = conversationMessages(args.payload);
    const newTailCharsByModel = new Map(
      args.candidateModels.map((model) => {
        const reasoningBucket = args.reasoningEffortByModel.get(model) ?? "off";
        const anchor = selectPromptAnchor(hits, model, reasoningBucket);
        const tail = anchor ? conversation.slice(anchor.depth) : args.payload.messages ?? [];
        return [model, JSON.stringify(tail).length];
      }),
    );
    costEstimates = estimateCandidateCosts({
      candidates: args.candidateModels,
      hits,
      incomingBlockCount: blockDepth,
      newTailCharsByModel,
      toolChoiceFp: args.fingerprints.tool_choice_fp,
      responseFormatFp: args.fingerprints.response_format_fp,
      pricing,
      reasoningEffortByModel: args.reasoningEffortByModel,
      averageOutputTokensByModel: Object.fromEntries(
        Object.entries(args.credentials.model_configs ?? {}).map(([model, config]) => [
          model,
          config.average_output_tokens ?? null,
        ]),
      ),
    });
  } catch (error) {
    console.error("cache cost estimation failed", error);
  }

  return { blockDepth, hits, costEstimates, previousDecision, pricing, conversationId };
}
