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
import {
  isReasoningEffort,
  routingCandidateKey,
  type CandidateCostEstimate,
  type ChainHits,
  type ChatCompletionRequest,
  type PreviousDecision,
  type ResolvedRouter,
  type RoutingCandidate,
  type RoutingStrategy,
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
  candidates: RoutingCandidate[];
  costEstimates: CandidateCostEstimate[];
  pruning: CandidatePruningAudit | null;
  prefix: InteractionPrefixContext;
};

// Router resolution only needs lookup hashes. Model-specific chains are
// derived after resolve, when the enabled providers and APIs are known.
export function derivePrefixLookupHashes(
  routerId: string,
  interaction: InteractionRequest,
): string[] {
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
  previousDecision?: PreviousDecision;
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
    modelThinkingLevels: args.credentials.model_thinking_levels,
  });
  const prefix = derivePrefixContext({
    routerId: args.routerId,
    interaction: args.interaction,
    candidateModels: configuredCandidateModels,
    metadataLookup,
  });
  const zdr = args.credentials.zdr === true;
  const strategy = routingStrategy(args.credentials);
  const previousDecision = compatiblePreviousDecision(
    args.previousDecision,
    compatible.candidates,
  );
  const cost = buildRoutingCostContext({
    payload: args.payload,
    chainsByModel: prefix.chainByModel,
    fingerprints: prefix.fingerprints,
    credentials: args.credentials,
    candidates: compatible.candidates,
    zdr,
    previousDecision,
  });
  const pruning = strategy === "slm"
    ? pruneSwitchCandidates({
        candidates: compatible.candidates,
        costEstimates: cost.costEstimates,
        previousDecision: cost.previousDecision,
        minSwitchSavingsRatio: MIN_SWITCH_SAVINGS_RATIO,
      })
    : null;

  return {
    ...cost,
    zdr,
    strategy,
    candidates: pruning?.candidates ?? compatible.candidates,
    costEstimates: pruning?.costEstimates ?? cost.costEstimates,
    reportingCostEstimates: cost.costEstimates,
    pruning: pruning?.audit ?? null,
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
  return credentials.routing_strategy === "heuristic" ||
      credentials.routing_strategy === "custom"
    ? credentials.routing_strategy
    : "slm";
}

function buildRoutingCostContext(args: {
  payload: ChatCompletionRequest;
  chainsByModel: ReadonlyMap<string, string[]>;
  fingerprints: { tool_choice_fp: string; response_format_fp: string };
  credentials: ResolvedRouter;
  candidates: RoutingCandidate[];
  zdr: boolean;
  previousDecision?: PreviousDecision;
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
  let previousDecision = args.previousDecision;
  const pricing = pricingLookupForRouter(args.credentials);
  let conversationId: string = randomUUID();

  try {
    hits = deriveModelChainHits(args.chainsByModel, args.credentials.prefix_hits);
    if (hits.deepest) {
      conversationId = hits.deepest.entry.conversation_id;
      previousDecision ??= previousDecisionFromHit(
        hits.deepest.entry,
        args.candidates,
        args.zdr,
      );
    }

    const conversation = conversationMessages(args.payload);
    const newTailCharsByCandidate = new Map(
      args.candidates.map((candidate) => {
        const anchor = selectPromptAnchor(
          hits,
          candidate.model,
          candidate.reasoningEffort,
        );
        const tail = anchor
          ? conversation.slice(anchor.depth)
          : args.payload.messages ?? [];
        return [routingCandidateKey(candidate), JSON.stringify(tail).length];
      }),
    );
    costEstimates = estimateCandidateCosts({
      candidates: args.candidates,
      hits,
      incomingBlockCount: blockDepth,
      newTailCharsByCandidate,
      toolChoiceFp: args.fingerprints.tool_choice_fp,
      responseFormatFp: args.fingerprints.response_format_fp,
      pricing,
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

  return {
    blockDepth,
    hits,
    costEstimates,
    previousDecision,
    pricing,
    conversationId,
  };
}

function compatiblePreviousDecision(
  previousDecision: PreviousDecision | undefined,
  candidates: RoutingCandidate[],
): PreviousDecision | undefined {
  if (previousDecision === undefined) return undefined;
  const previousKey = routingCandidateKey(previousDecision);
  return candidates.some((candidate) => routingCandidateKey(candidate) === previousKey)
    ? previousDecision
    : undefined;
}

function previousDecisionFromHit(
  entry: NonNullable<ResolvedRouter["prefix_hits"]>[number],
  candidates: RoutingCandidate[],
  zdr: boolean,
): PreviousDecision | undefined {
  const candidateKeys = new Set(candidates.map(routingCandidateKey));
  const uniqueCandidateForModel = (model: string): RoutingCandidate | null => {
    const matching = candidates.filter((candidate) => candidate.model === model);
    return matching.length === 1 ? matching[0] : null;
  };
  const nextEffort = entry.next_reasoning_effort;
  const storedNext = entry.next_model
    ? isReasoningEffort(nextEffort)
      ? { model: entry.next_model, reasoningEffort: nextEffort }
      : uniqueCandidateForModel(entry.next_model)
    : null;
  const serving = isReasoningEffort(entry.reasoning_bucket)
    ? { model: entry.model, reasoningEffort: entry.reasoning_bucket }
    : uniqueCandidateForModel(entry.model);
  const storedNextIsCandidate = Boolean(
    storedNext && candidateKeys.has(routingCandidateKey(storedNext)),
  );
  const selected = storedNext && storedNextIsCandidate
    ? storedNext
    : serving && candidateKeys.has(routingCandidateKey(serving))
      ? serving
      : null;
  if (!selected) return undefined;
  const storedNextWasRejected = Boolean(entry.next_model) && !storedNextIsCandidate;
  return {
    ...selected,
    reason: zdr || storedNextWasRejected ? "" : (entry.reason ?? ""),
  };
}
