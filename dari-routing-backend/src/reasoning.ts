import { HttpError } from "./errors";
import { isRecord } from "./types";
import type { ChatCompletionRequest, ReasoningEffort } from "./types";

const REASONING_EFFORT_ORDER: readonly ReasoningEffort[] = ["off", "minimal", "low", "medium", "high", "xhigh"];
const REASONING_EFFORTS: ReadonlySet<string> = new Set(REASONING_EFFORT_ORDER);
export const DEFAULT_REQUIRED_REASONING: ReasoningEffort = "medium";

export function validateReasoningOptions(request: ChatCompletionRequest): void {
  normalizeRequestedReasoning(request);
}

export function normalizeRequestedReasoning(request: ChatCompletionRequest): ReasoningEffort | undefined {
  const effort = request.reasoning_effort;
  if (request.reasoning !== undefined && !isRecord(request.reasoning)) {
    throw new HttpError(400, "reasoning must be an object.", "invalid_request_error", "reasoning");
  }
  const nestedEffort = request.reasoning?.effort;

  if (effort !== undefined && !isReasoningEffort(effort)) {
    throw new HttpError(400, "reasoning_effort is not supported.", "unsupported_reasoning_effort", "reasoning_effort");
  }
  if (nestedEffort !== undefined && !isReasoningEffort(nestedEffort)) {
    throw new HttpError(400, "reasoning.effort is not supported.", "unsupported_reasoning_effort", "reasoning.effort");
  }
  if (effort !== undefined && nestedEffort !== undefined && effort !== nestedEffort) {
    throw new HttpError(
      400,
      "reasoning_effort and reasoning.effort must match when both are provided.",
      "invalid_request_error",
      "reasoning_effort"
    );
  }
  return effort ?? nestedEffort;
}

export function effectiveReasoningForModel(args: {
  request: ChatCompletionRequest;
  selectedModel: string;
  supportedLevels: string[];
}): ReasoningEffort | undefined {
  const requested = normalizeRequestedReasoning(args.request);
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

function implicitReasoningEffort(supportedLevels: string[]): ReasoningEffort | undefined {
  if (supportedLevels.includes("off")) return undefined;
  if (supportedLevels.includes(DEFAULT_REQUIRED_REASONING)) return DEFAULT_REQUIRED_REASONING;
  return REASONING_EFFORT_ORDER.find((level) => level !== "off" && supportedLevels.includes(level)) ?? DEFAULT_REQUIRED_REASONING;
}

function isReasoningEffort(value: string): value is ReasoningEffort {
  return REASONING_EFFORTS.has(value);
}
