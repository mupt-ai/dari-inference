import { HttpError } from "../http/errors";
import type { InteractionRequest } from "../interaction/types";
import {
  completeInteractionModel,
  type ProviderCompletion,
} from "../providers/pi";

export const DEFAULT_SELECTOR_MODEL = "openai/gpt-5.6-luna";

export function configuredSelectorModel(): string {
  return process.env.DARI_ROUTING_SELECTOR_MODEL ?? DEFAULT_SELECTOR_MODEL;
}

export function completeWithSelectorModel(args: {
  request: InteractionRequest;
  sessionId?: string;
}): Promise<ProviderCompletion> {
  const apiKey = process.env.DARI_ROUTING_SELECTOR_API_KEY;
  if (!apiKey) {
    throw new HttpError(
      500,
      "DARI_ROUTING_SELECTOR_API_KEY is not configured.",
      "configuration_error",
    );
  }
  return completeInteractionModel({
    model: configuredSelectorModel(),
    request: args.request,
    apiKey,
    sessionId: args.sessionId,
  });
}
