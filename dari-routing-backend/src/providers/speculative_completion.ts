import type { PricingLookup } from "../context/cost";
import type { InteractionRequest } from "../interaction/types";
import type { PreviousDecision, ResolvedRouter } from "../types";
import {
  completeProvider,
  providerCallConfigForModel,
  type SpeculativeProvider,
} from "./execution";

export function speculativeRoutingModel(args: {
  enabled: boolean;
  previousDecision?: PreviousDecision;
  candidateModels: string[];
  credentials: ResolvedRouter;
}): string | null {
  const model = args.previousDecision?.model;
  if (!args.enabled || !model || !args.candidateModels.includes(model)) return null;
  if (args.credentials.credit_exhausted) return null;
  return model;
}

export function startSpeculativeRoutingProvider(args: {
  enabled: boolean;
  previousDecision?: PreviousDecision;
  candidateModels: string[];
  interaction: InteractionRequest;
  credentials: ResolvedRouter;
  pricing: PricingLookup;
  conversationId: string;
  promptCacheKey?: string;
}): SpeculativeProvider | null {
  const model = speculativeRoutingModel(args);
  if (!model) return null;
  try {
    const execution = providerCallConfigForModel({
      model,
      credentials: args.credentials,
      pricing: args.pricing,
      conversationId: args.conversationId,
      promptCacheKey: args.promptCacheKey,
      defaultReasoningEffort: args.credentials.default_reasoning_effort,
    });
    const promise = completeProvider({ interaction: args.interaction, execution });
    // The selector can choose another model. Observe discarded failures so a
    // losing speculative request never becomes an unhandled rejection.
    promise.catch(() => undefined);
    return { model, promise };
  } catch {
    return null;
  }
}
