import { HttpError } from "../http/errors";
import { isRecord } from "../types";
import type { ReasoningEffort } from "../types";

type ReasoningRequest = {
  reasoning_effort?: ReasoningEffort;
  reasoning?: { effort?: ReasoningEffort };
};

const REASONING_EFFORT_ORDER: readonly ReasoningEffort[] = ["off", "minimal", "low", "medium", "high", "xhigh"];
const REASONING_EFFORTS: ReadonlySet<string> = new Set(REASONING_EFFORT_ORDER);

export function validateReasoningOptions(request: ReasoningRequest): void {
  normalizeRequestedReasoning(request);
}

export function normalizeRequestedReasoning(request: ReasoningRequest): ReasoningEffort | undefined {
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
  request: ReasoningRequest;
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

// Omitted reasoning defaults to medium (or the closest supported level),
// never to "off". This keeps Dari's default uniform across providers and
// avoids provider-specific implicit behavior: live probes showed that
// omitting the field means quiet on some models, default reasoning on
// others, and a hard provider 400 on o-series (pi-ai injects effort "none",
// which they reject). Explicit "off" remains available on models that
// support a true non-reasoning mode.
const IMPLICIT_REASONING_PREFERENCE: readonly ReasoningEffort[] = ["medium", "low", "high", "minimal", "xhigh"];

function implicitReasoningEffort(supportedLevels: string[]): ReasoningEffort | undefined {
  // Models with no non-off level (non-reasoning models) keep omitting the
  // reasoning field entirely.
  return IMPLICIT_REASONING_PREFERENCE.find((level) => supportedLevels.includes(level));
}

export function isReasoningEffort(value: string): value is ReasoningEffort {
  return REASONING_EFFORTS.has(value);
}
