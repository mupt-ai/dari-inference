import type { PricingLookup } from "../context/cost";
import type {
  ChatCompletionRequest,
  PreviousDecision,
  ResolvedRouter,
} from "../types";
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
  payload: ChatCompletionRequest;
  credentials: ResolvedRouter;
  pricing: PricingLookup | null;
  conversationId: string;
}): SpeculativeProvider | null {
  const model = speculativeRoutingModel(args);
  if (!model) return null;
  try {
    const execution = providerCallConfigForModel({
      model,
      credentials: args.credentials,
      pricing: args.pricing,
      conversationId: args.conversationId,
      defaultReasoningEffort: args.credentials.default_reasoning_effort,
    });
    const promise = completeProvider({ payload: args.payload, execution });
    // The selector may choose a different model, in which case this provider
    // result is deliberately ignored. Observe rejections so a discarded
    // speculative call never becomes an unhandled rejection.
    promise.catch(() => undefined);
    return { model, promise };
  } catch {
    return null;
  }
}
