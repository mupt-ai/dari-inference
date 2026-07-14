import { HttpError } from "../http/errors";
import type { InteractionRequest } from "../interaction/types";
import type { ReasoningEffort } from "../types";

type ReasoningRequest = Pick<InteractionRequest, "reasoning">;

export function requestedReasoningEffort(request: ReasoningRequest): ReasoningEffort | undefined {
  return request.reasoning?.effort;
}

export function effectiveReasoningForModel(args: {
  request: ReasoningRequest;
  selectedModel: string;
  supportedLevels: string[];
  selectedReasoningEffort?: ReasoningEffort;
}): ReasoningEffort | undefined {
  const requested =
    requestedReasoningEffort(args.request) ?? args.selectedReasoningEffort;
  const effective = requested ?? implicitReasoningEffort(args.supportedLevels);
  if (effective === undefined) return undefined;

  if (!args.supportedLevels.includes(effective)) {
    throw new HttpError(
      400,
      `reasoning_effort '${effective}' is not supported by ${args.selectedModel}. Supported values: ${args.supportedLevels.join(", ")}.`,
      "unsupported_reasoning_effort",
      "reasoning_effort"
    );
  }
  return effective === "off" ? undefined : effective;
}

// Routed serving always supplies the selected pair's effort. For direct
// internal provider calls that do not (currently the selector), prefer medium
// or the closest supported level instead of relying on provider-specific
// implicit behavior. Explicit "off" remains available for routed candidates
// that support a true non-reasoning mode.
const IMPLICIT_REASONING_PREFERENCE: readonly ReasoningEffort[] = ["medium", "low", "high", "minimal", "xhigh", "max"];

function implicitReasoningEffort(supportedLevels: string[]): ReasoningEffort | undefined {
  // Models with no non-off level (non-reasoning models) keep omitting the
  // reasoning field entirely.
  return IMPLICIT_REASONING_PREFERENCE.find((level) => supportedLevels.includes(level));
}
