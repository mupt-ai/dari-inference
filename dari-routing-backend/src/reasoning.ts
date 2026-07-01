import { HttpError } from "./errors";
import { isRecord } from "./types";
import type { ChatCompletionRequest, ReasoningEffort } from "./types";

const REASONING_EFFORTS: ReadonlySet<string> = new Set(["off", "minimal", "low", "medium", "high", "xhigh"]);
export const DEFAULT_REQUIRED_REASONING: ReasoningEffort = "medium";

export const REASONING_REQUIRED_MODELS: ReadonlySet<string> = new Set([
  "anthropic/claude-fable-5",
  "baseten/deepseek-ai/DeepSeek-V4-Pro",
  "baseten/openai/gpt-oss-120b",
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
  implicitReasoningEffort?: ReasoningEffort;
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

  const effective =
    requested ??
    (REASONING_REQUIRED_MODELS.has(args.selectedModel)
      ? DEFAULT_REQUIRED_REASONING
      : args.implicitReasoningEffort);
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
