import { isRecord } from "@dari/router-core";

import { HttpError } from "../http/errors";

export type GrpoPolicyCompletion = {
  completion: string;
  model: string;
  hfAdapterRevision: string;
  promptTokens: number;
  completionTokens: number;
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
  const completion = parseChoice(value.choices);
  const usage = parseUsage(value.usage);
  const metadata = parseServingMetadata(value.x_modal, usage.completionTokens);
  return {
    completion,
    model: expectedModel,
    hfAdapterRevision: metadata.hfAdapterRevision,
    promptTokens: usage.promptTokens,
    completionTokens: usage.completionTokens,
    inferenceLatencyMs: metadata.inferenceLatencyMs,
  };
}

function parseChoice(value: unknown): string {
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
  return message.content;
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

function parseServingMetadata(
  value: unknown,
  completionTokens: number,
): { hfAdapterRevision: string; inferenceLatencyMs: number } {
  if (
    !isRecord(value) ||
    typeof value.hf_adapter_revision !== "string" ||
    value.hf_adapter_revision.length === 0 ||
    !nonNegativeIntegerArray(value.completion_token_ids) ||
    value.completion_token_ids.length === 0 ||
    value.completion_token_ids.length !== completionTokens ||
    typeof value.inference_latency_ms !== "number" ||
    !Number.isFinite(value.inference_latency_ms) ||
    value.inference_latency_ms < 0
  ) {
    throw invalidPolicyResponse();
  }
  return {
    hfAdapterRevision: value.hf_adapter_revision,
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

function nonNegativeIntegerArray(value: unknown): value is number[] {
  return (
    Array.isArray(value) &&
    value.every((entry) => Number.isSafeInteger(entry) && entry >= 0)
  );
}

function nonNegativeInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}
