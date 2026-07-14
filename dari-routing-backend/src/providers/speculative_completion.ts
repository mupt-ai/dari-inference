import type { PricingLookup } from "../context/cost";
import type { InteractionRequest } from "../interaction/types";
import {
  sameRoutingCandidate,
  type PreviousDecision,
  type ResolvedRouter,
  type RoutingCandidate,
} from "../types";
import {
  completeProvider,
  providerCallConfigForModel,
  type SpeculativeProvider,
} from "./execution";

export function speculativeRoutingCandidate(args: {
  enabled: boolean;
  previousDecision?: PreviousDecision;
  candidates: RoutingCandidate[];
  credentials: ResolvedRouter;
}): RoutingCandidate | null {
  const previous = args.previousDecision
    ? {
        model: args.previousDecision.model,
        reasoningEffort: args.previousDecision.reasoningEffort,
      }
    : null;
  if (
    !args.enabled ||
    !previous ||
    !args.candidates.some((candidate) => sameRoutingCandidate(candidate, previous))
  ) {
    return null;
  }
  if (args.credentials.credit_exhausted) return null;
  return previous;
}

export function startSpeculativeRoutingProvider(args: {
  enabled: boolean;
  previousDecision?: PreviousDecision;
  candidates: RoutingCandidate[];
  interaction: InteractionRequest;
  credentials: ResolvedRouter;
  pricing: PricingLookup;
  conversationId: string;
  promptCacheKey?: string;
}): SpeculativeProvider | null {
  const candidate = speculativeRoutingCandidate(args);
  if (!candidate) return null;
  try {
    const execution = providerCallConfigForModel({
      model: candidate.model,
      reasoningEffort: candidate.reasoningEffort,
      credentials: args.credentials,
      pricing: args.pricing,
      conversationId: args.conversationId,
      promptCacheKey: args.promptCacheKey,
    });
    const promise = completeProvider({ interaction: args.interaction, execution });
    promise.catch(() => undefined);
    return { ...candidate, promise };
  } catch {
    return null;
  }
}
