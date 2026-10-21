import { isRecord } from "@mupt-ai/dari-router/policy-engine";

import { HttpError } from "@mupt-ai/dari-gateway/http/errors";

export type GrpoPolicyCompletion = {
  completion: string;
  reasoning: string | undefined;
  model: string;
  hfAdapterRevision: string;
  promptTokens: number;
  completionTokens: number;
  thinkingTokens: number;
  inferenceLatencyMs: number;
};

export function parseGrpoPolicyCompletion(
  value: unknown,
  expectedModel: string,
): GrpoPolicyCompletion {
  if (
    !isRecord(value) ||
    value.object !== "chat.completion" ||
    value.model !== expectedModel
  ) {
    throw invalidPolicyResponse();
  }
  const { completion, reasoning } = parseChoice(value.choices);
  const usage = parseUsage(value.usage);
  const metadata = parseServingMetadata(value.x_modal);
  return {
    completion,
    reasoning,
    model: expectedModel,
    hfAdapterRevision: metadata.hfAdapterRevision,
    promptTokens: usage.promptTokens,
    completionTokens: usage.completionTokens,
    thinkingTokens: metadata.thinkingTokens,
    inferenceLatencyMs: metadata.inferenceLatencyMs,
  };
}

// Message content is always the bare action JSON; the thinking trace that
// preceded it arrives separately as reasoning_content. Older serving builds
// omit the field, so its absence stays valid.
function parseChoice(value: unknown): {
  completion: string;
  reasoning: string | undefined;
} {
  if (!Array.isArray(value) || value.length !== 1 || !isRecord(value[0])) {
    throw invalidPolicyResponse();
  }
  const choice = value[0];
  const message = choice.message;
  if (
    choice.index !== 0 ||
    choice.finish_reason !== "stop" ||
    !isRecord(message) ||
    message.role !== "assistant" ||
    typeof message.content !== "string" ||
    message.content.length === 0
  ) {
    throw invalidPolicyResponse();
  }
  const reasoning = message.reasoning_content;
  if (reasoning !== undefined && typeof reasoning !== "string") {
    throw invalidPolicyResponse();
  }
  return {
    completion: message.content,
    reasoning: reasoning === undefined || reasoning === "" ? undefined : reasoning,
  };
}

function parseUsage(value: unknown): {
  promptTokens: number;
  completionTokens: number;
} {
  if (
    !isRecord(value) ||
    !nonNegativeInteger(value.prompt_tokens) ||
    !nonNegativeInteger(value.completion_tokens) ||
    !nonNegativeInteger(value.total_tokens) ||
    value.total_tokens !== value.prompt_tokens + value.completion_tokens
  ) {
    throw invalidPolicyResponse();
  }
  return {
    promptTokens: value.prompt_tokens,
    completionTokens: value.completion_tokens,
  };
}

function parseServingMetadata(value: unknown): { hfAdapterRevision: string; thinkingTokens: number; inferenceLatencyMs: number } {
  if (
    !isRecord(value) ||
    typeof value.hf_adapter_revision !== "string" ||
    value.hf_adapter_revision.length === 0 ||
    !nonNegativeInteger(value.thinking_tokens) ||
    typeof value.inference_latency_ms !== "number" ||
    !Number.isFinite(value.inference_latency_ms) ||
    value.inference_latency_ms < 0
  ) {
    throw invalidPolicyResponse();
  }
  return {
    hfAdapterRevision: value.hf_adapter_revision,
    thinkingTokens: value.thinking_tokens,
    inferenceLatencyMs: value.inference_latency_ms,
  };
}

function invalidPolicyResponse(): HttpError {
  return new HttpError(
    502,
    "GRPO policy returned an invalid response.",
    "selector_invalid_response",
  );
}

function nonNegativeInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}
