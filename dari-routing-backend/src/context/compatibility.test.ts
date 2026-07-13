import { expect, test } from "bun:test";

import { resolveReasoningCompatibleCandidates } from "./compatibility";
import { HttpError } from "../http/errors";
import type { ModelRuntimeMetadata } from "../providers/pi";
import type { ChatCompletionRequest } from "../types";

const BASE_REQUEST: ChatCompletionRequest = {
  model: "dari/routing",
  messages: [{ role: "user", content: "hello" }],
};

test("filters candidates that do not support explicit reasoning effort", () => {
  const compatible = resolveReasoningCompatibleCandidates({
    request: { ...BASE_REQUEST, reasoning_effort: "high" },
    candidateModels: ["openai/gpt-4.1-mini", "fireworks/deepseek-ai/DeepSeek-V4-Pro"],
    metadataLookup: metadataLookup({
      "openai/gpt-4.1-mini": metadata(["off"]),
      "fireworks/deepseek-ai/DeepSeek-V4-Pro": metadata(["off", "minimal", "low", "medium", "high"]),
    }),
  });

  expect(compatible.candidateModels).toEqual(["fireworks/deepseek-ai/DeepSeek-V4-Pro"]);
  expect(compatible.reasoningEffortByModel.get("fireworks/deepseek-ai/DeepSeek-V4-Pro")).toBe("high");
});

test("filters required-reasoning models when request explicitly asks for off", () => {
  const compatible = resolveReasoningCompatibleCandidates({
    request: { ...BASE_REQUEST, reasoning_effort: "off" },
    candidateModels: ["fireworks/zai-org/GLM-5.2", "openai/gpt-4.1-mini"],
    metadataLookup: metadataLookup({
      "fireworks/zai-org/GLM-5.2": metadata(["medium", "high"]),
      "openai/gpt-4.1-mini": metadata(["off"]),
    }),
  });

  expect(compatible.candidateModels).toEqual(["openai/gpt-4.1-mini"]);
  expect(compatible.reasoningEffortByModel.get("openai/gpt-4.1-mini")).toBeUndefined();
});

test("uses the lowest supported implicit reasoning level when medium is unavailable", () => {
  const compatible = resolveReasoningCompatibleCandidates({
    request: BASE_REQUEST,
    candidateModels: ["openai/o3-mini", "openai/o3"],
    metadataLookup: metadataLookup({
      "openai/o3-mini": metadata(["low", "high"]),
      "openai/o3": metadata(["low", "medium", "high"]),
    }),
  });

  expect(compatible.candidateModels).toEqual(["openai/o3-mini", "openai/o3"]);
  expect(compatible.reasoningEffortByModel.get("openai/o3-mini")).toBe("low");
  expect(compatible.reasoningEffortByModel.get("openai/o3")).toBe("medium");
});

test("implicit default prefers medium then the closest supported level", () => {
  const lowHigh = resolveReasoningCompatibleCandidates({
    request: BASE_REQUEST,
    candidateModels: ["openai/o3-mini"],
    metadataLookup: metadataLookup({ "openai/o3-mini": metadata(["low", "high"]) }),
  });
  expect(lowHigh.reasoningEffortByModel.get("openai/o3-mini")).toBe("low");

  const highOnly = resolveReasoningCompatibleCandidates({
    request: BASE_REQUEST,
    candidateModels: ["openai/o3-mini"],
    metadataLookup: metadataLookup({ "openai/o3-mini": metadata(["high", "xhigh"]) }),
  });
  expect(highOnly.reasoningEffortByModel.get("openai/o3-mini")).toBe("high");

  // Off-capable models also default to medium now, not to omission.
  const withOff = resolveReasoningCompatibleCandidates({
    request: BASE_REQUEST,
    candidateModels: ["openai/gpt-5.2"],
    metadataLookup: metadataLookup({ "openai/gpt-5.2": metadata(["off", "low", "medium", "high"]) }),
  });
  expect(withOff.reasoningEffortByModel.get("openai/gpt-5.2")).toBe("medium");

  // Non-reasoning models keep omitting the field.
  const offOnly = resolveReasoningCompatibleCandidates({
    request: BASE_REQUEST,
    candidateModels: ["openai/gpt-4.1-mini"],
    metadataLookup: metadataLookup({ "openai/gpt-4.1-mini": metadata(["off"]) }),
  });
  expect(offOnly.reasoningEffortByModel.get("openai/gpt-4.1-mini")).toBeUndefined();
});

test("router default thinking level filters candidates when request omits reasoning", () => {
  const compatible = resolveReasoningCompatibleCandidates({
    request: BASE_REQUEST,
    candidateModels: ["openai/gpt-4.1-mini", "fireworks/deepseek-ai/DeepSeek-V4-Pro"],
    metadataLookup: metadataLookup({
      "openai/gpt-4.1-mini": metadata(["off"]),
      "fireworks/deepseek-ai/DeepSeek-V4-Pro": metadata(["off", "low", "medium", "high"]),
    }),
    defaultReasoningEffort: "high",
  });

  expect(compatible.candidateModels).toEqual(["fireworks/deepseek-ai/DeepSeek-V4-Pro"]);
  expect(compatible.reasoningEffortByModel.get("fireworks/deepseek-ai/DeepSeek-V4-Pro")).toBe("high");
});

test("router-enabled thinking levels narrow otherwise supported candidates", () => {
  const compatible = resolveReasoningCompatibleCandidates({
    request: { ...BASE_REQUEST, reasoning_effort: "high" },
    candidateModels: ["openai/gpt-5.5", "fireworks/deepseek-ai/DeepSeek-V4-Pro"],
    metadataLookup: metadataLookup({
      "openai/gpt-5.5": metadata(["off", "low", "medium", "high"]),
      "fireworks/deepseek-ai/DeepSeek-V4-Pro": metadata(["off", "low", "medium", "high"]),
    }),
    modelThinkingLevels: {
      "openai/gpt-5.5": ["low", "medium"],
      "fireworks/deepseek-ai/DeepSeek-V4-Pro": ["medium", "high"],
    },
  });

  expect(compatible.candidateModels).toEqual([
    "fireworks/deepseek-ai/DeepSeek-V4-Pro",
  ]);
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
