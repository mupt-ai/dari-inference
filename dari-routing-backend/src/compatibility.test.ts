import { expect, test } from "bun:test";

import { resolveReasoningCompatibleCandidates } from "./compatibility";
import { HttpError } from "./errors";
import type { ModelRuntimeMetadata } from "./pi";
import type { ChatCompletionRequest } from "./types";

const BASE_REQUEST: ChatCompletionRequest = {
  model: "dari/routing",
  messages: [{ role: "user", content: "hello" }],
};

test("filters candidates that do not support explicit reasoning effort", () => {
  const compatible = resolveReasoningCompatibleCandidates({
    request: { ...BASE_REQUEST, reasoning_effort: "xhigh" },
    candidateModels: ["openai/gpt-4.1-mini", "baseten/deepseek-ai/DeepSeek-V4-Pro"],
    metadataLookup: metadataLookup({
      "openai/gpt-4.1-mini": metadata(["off"]),
      "baseten/deepseek-ai/DeepSeek-V4-Pro": metadata(["off", "low", "medium", "high", "xhigh"]),
    }),
  });

  expect(compatible.candidateModels).toEqual(["baseten/deepseek-ai/DeepSeek-V4-Pro"]);
  expect(compatible.reasoningEffortByModel.get("baseten/deepseek-ai/DeepSeek-V4-Pro")).toBe("xhigh");
});

test("filters required-reasoning models when request explicitly asks for off", () => {
  const compatible = resolveReasoningCompatibleCandidates({
    request: { ...BASE_REQUEST, reasoning_effort: "off" },
    candidateModels: ["baseten/deepseek-ai/DeepSeek-V4-Pro", "openai/gpt-4.1-mini"],
    metadataLookup: metadataLookup({
      "baseten/deepseek-ai/DeepSeek-V4-Pro": metadata(["off", "medium"]),
      "openai/gpt-4.1-mini": metadata(["off"]),
    }),
  });

  expect(compatible.candidateModels).toEqual(["openai/gpt-4.1-mini"]);
  expect(compatible.reasoningEffortByModel.get("openai/gpt-4.1-mini")).toBeUndefined();
});

test("filters OpenAI Responses candidates that cannot satisfy implicit medium reasoning", () => {
  const compatible = resolveReasoningCompatibleCandidates({
    request: BASE_REQUEST,
    candidateModels: ["openai/o3-mini", "openai/o3"],
    metadataLookup: metadataLookup({
      "openai/o3-mini": metadata(["low", "high"], openAiResponsesReasoningModel()),
      "openai/o3": metadata(["low", "medium", "high"], openAiResponsesReasoningModel()),
    }),
  });

  expect(compatible.candidateModels).toEqual(["openai/o3"]);
  expect(compatible.reasoningEffortByModel.get("openai/o3")).toBe("medium");
});

test("fails before routing when no candidate can satisfy requested reasoning", () => {
  expect(() =>
    resolveReasoningCompatibleCandidates({
      request: { ...BASE_REQUEST, reasoning_effort: "high" },
      candidateModels: ["openai/gpt-4.1-mini"],
      metadataLookup: metadataLookup({
        "openai/gpt-4.1-mini": metadata(["off"]),
      }),
    })
  ).toThrow(HttpError);
});

function metadataLookup(entries: Record<string, ModelRuntimeMetadata>) {
  return (modelId: string) =>
    entries[modelId] ?? metadata(["off", "minimal", "low", "medium", "high", "xhigh"]);
}

function metadata(
  supportedThinkingLevels: string[],
  model: Record<string, unknown> = { reasoning: false }
): ModelRuntimeMetadata {
  return { model, supportedThinkingLevels };
}

function openAiResponsesReasoningModel(): Record<string, unknown> {
  return {
    api: "openai-responses",
    reasoning: true,
  };
}
