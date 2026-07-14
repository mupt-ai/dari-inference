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
  defaultReasoningEffort?: ReasoningEffort;
}): ReasoningEffort | undefined {
  const requested = requestedReasoningEffort(args.request) ?? args.defaultReasoningEffort;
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

// Omitted reasoning defaults to medium (or the closest supported level),
// never to "off". This keeps Dari's default uniform across providers and
// avoids provider-specific implicit behavior: live probes showed that
// omitting the field means quiet on some models, default reasoning on
// others, and a hard provider 400 on o-series (pi-ai injects effort "none",
// which they reject). Explicit "off" remains available on models that
// support a true non-reasoning mode.
const IMPLICIT_REASONING_PREFERENCE: readonly ReasoningEffort[] = ["medium", "low", "high", "minimal", "xhigh", "max"];

function implicitReasoningEffort(supportedLevels: string[]): ReasoningEffort | undefined {
  // Models with no non-off level (non-reasoning models) keep omitting the
  // reasoning field entirely.
  return IMPLICIT_REASONING_PREFERENCE.find((level) => supportedLevels.includes(level));
}
