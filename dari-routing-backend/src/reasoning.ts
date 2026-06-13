import { HttpError } from "./errors";
import type { ChatCompletionRequest, ReasoningEffort } from "./types";

const REASONING_EFFORTS: ReadonlySet<string> = new Set(["off", "minimal", "low", "medium", "high", "xhigh"]);
const DEFAULT_REQUIRED_REASONING: ReasoningEffort = "medium";

const REASONING_REQUIRED_MODELS: ReadonlySet<string> = new Set([
  "anthropic/claude-fable-5",
  "openrouter/anthropic/claude-fable-5",
  "openrouter/google/gemini-3.1-pro-preview",
  "openrouter/google/gemini-3.5-flash",
  "openrouter/google/gemini-2.5-pro",
]);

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
  if (requested === "off" && REASONING_REQUIRED_MODELS.has(args.selectedModel)) {
    throw new HttpError(
      400,
      `reasoning_effort 'off' is not supported by ${args.selectedModel} because the model requires reasoning.`,
      "unsupported_reasoning_effort",
      "reasoning_effort"
    );
  }

  const effective = requested ?? (REASONING_REQUIRED_MODELS.has(args.selectedModel) ? DEFAULT_REQUIRED_REASONING : undefined);
  if (effective === undefined || effective === "off") return undefined;

  if (!args.supportedLevels.includes(effective)) {
    throw new HttpError(
      400,
      `reasoning_effort '${effective}' is not supported by ${args.selectedModel}. Supported values: ${args.supportedLevels.join(", ")}.`,
      "unsupported_reasoning_effort",
      "reasoning_effort"
    );
  }
  return effective;
}

function isReasoningEffort(value: string): value is ReasoningEffort {
  return REASONING_EFFORTS.has(value);
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
