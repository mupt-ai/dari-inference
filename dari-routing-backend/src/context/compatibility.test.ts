import { expect, test } from "bun:test";

import { resolveCompatibleCandidates } from "./compatibility";
import { HttpError } from "../http/errors";
import { chatCompletionsToInteraction } from "../interaction/chat_completions";
import type { InteractionRequest } from "../interaction/types";
import type { ModelRuntimeMetadata } from "../providers/pi";

const BASE_REQUEST: InteractionRequest = chatCompletionsToInteraction({
  model: "dari/routing",
  messages: [{ role: "user", content: "hello" }],
});

test("filters candidates that do not support explicit reasoning effort", () => {
  const compatible = resolveCompatibleCandidates({
    request: { ...BASE_REQUEST, reasoning: { effort: "high" } },
    requiredCapabilities: [],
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
  const compatible = resolveCompatibleCandidates({
    request: { ...BASE_REQUEST, reasoning: { effort: "off" } },
    requiredCapabilities: [],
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
  const compatible = resolveCompatibleCandidates({
    request: BASE_REQUEST,
    requiredCapabilities: [],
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
  const lowHigh = resolveCompatibleCandidates({
    request: BASE_REQUEST,
    requiredCapabilities: [],
    candidateModels: ["openai/o3-mini"],
    metadataLookup: metadataLookup({ "openai/o3-mini": metadata(["low", "high"]) }),
  });
  expect(lowHigh.reasoningEffortByModel.get("openai/o3-mini")).toBe("low");

  const highOnly = resolveCompatibleCandidates({
    request: BASE_REQUEST,
    requiredCapabilities: [],
    candidateModels: ["openai/o3-mini"],
    metadataLookup: metadataLookup({ "openai/o3-mini": metadata(["high", "xhigh"]) }),
  });
  expect(highOnly.reasoningEffortByModel.get("openai/o3-mini")).toBe("high");

  // Off-capable models also default to medium now, not to omission.
  const withOff = resolveCompatibleCandidates({
    request: BASE_REQUEST,
    requiredCapabilities: [],
    candidateModels: ["openai/gpt-5.2"],
    metadataLookup: metadataLookup({ "openai/gpt-5.2": metadata(["off", "low", "medium", "high"]) }),
  });
  expect(withOff.reasoningEffortByModel.get("openai/gpt-5.2")).toBe("medium");

  // Non-reasoning models keep omitting the field.
  const offOnly = resolveCompatibleCandidates({
    request: BASE_REQUEST,
    requiredCapabilities: [],
    candidateModels: ["openai/gpt-4.1-mini"],
    metadataLookup: metadataLookup({ "openai/gpt-4.1-mini": metadata(["off"]) }),
  });
  expect(offOnly.reasoningEffortByModel.get("openai/gpt-4.1-mini")).toBeUndefined();
});

test("router default thinking level filters candidates when request omits reasoning", () => {
  const compatible = resolveCompatibleCandidates({
    request: BASE_REQUEST,
    requiredCapabilities: [],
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
  const compatible = resolveCompatibleCandidates({
    request: { ...BASE_REQUEST, reasoning: { effort: "high" } },
    requiredCapabilities: [],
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
    resolveCompatibleCandidates({
      request: { ...BASE_REQUEST, reasoning: { effort: "high" } },
      requiredCapabilities: [],
      candidateModels: ["openai/gpt-4.1-mini"],
      metadataLookup: metadataLookup({
        "openai/gpt-4.1-mini": metadata(["off"]),
      }),
    })
  ).toThrow(HttpError);
});

test("filters Anthropic forced tool choice when reasoning is enabled", () => {
  const compatible = resolveCompatibleCandidates({
    request: { ...BASE_REQUEST, toolChoice: "required" },
    requiredCapabilities: [],
    candidateModels: ["anthropic/claude-sonnet-4-6", "openai/gpt-5.5"],
    metadataLookup: metadataLookup({
      "anthropic/claude-sonnet-4-6": metadata(
        ["medium", "high"],
        { provider: "anthropic", api: "anthropic-messages", id: "claude-sonnet-4-6", reasoning: true }
      ),
      "openai/gpt-5.5": metadata(
        ["off", "medium", "high"],
        { provider: "openai", api: "openai-responses", id: "gpt-5.5", reasoning: true }
      ),
    }),
  });

  expect(compatible.candidateModels).toEqual(["openai/gpt-5.5"]);
});

test("fails before selection when only reasoning-enabled Anthropic can serve forced tool choice", () => {
  expect(() =>
    resolveCompatibleCandidates({
      request: { ...BASE_REQUEST, toolChoice: { kind: "function", name: "read_file" } },
      requiredCapabilities: [],
      candidateModels: ["anthropic/claude-sonnet-4-6"],
      metadataLookup: metadataLookup({
        "anthropic/claude-sonnet-4-6": metadata(
          ["medium", "high"],
          { provider: "anthropic", api: "anthropic-messages", id: "claude-sonnet-4-6", reasoning: true }
        ),
      }),
    })
  ).toThrow("Forced tool choice is not supported");
});

test("filters text-only candidates when image input is required", () => {
  const compatible = resolveCompatibleCandidates({
    request: BASE_REQUEST,
    requiredCapabilities: ["image_input"],
    candidateModels: ["openai/gpt-5.5", "fireworks/deepseek-ai/DeepSeek-V4-Pro"],
    metadataLookup: metadataLookup({
      "openai/gpt-5.5": metadata(["off", "medium", "high"], { input: ["text", "image"] }),
      "fireworks/deepseek-ai/DeepSeek-V4-Pro": metadata(["off", "medium", "high"], { input: ["text"] }),
    }),
  });

  expect(compatible.candidateModels).toEqual(["openai/gpt-5.5"]);
});

test("fails before selection when no enabled model accepts image input", () => {
  expect(() =>
    resolveCompatibleCandidates({
      request: BASE_REQUEST,
      requiredCapabilities: ["image_input"],
      candidateModels: ["fireworks/deepseek-ai/DeepSeek-V4-Pro"],
      metadataLookup: metadataLookup({
        "fireworks/deepseek-ai/DeepSeek-V4-Pro": metadata(["off", "medium", "high"], { input: ["text"] }),
      }),
    })
  ).toThrow("Image input is not supported by any enabled model");
});

test("filters candidates whose provider API cannot carry structured output", () => {
  const compatible = resolveCompatibleCandidates({
    request: BASE_REQUEST,
    requiredCapabilities: ["structured_output"],
    candidateModels: ["anthropic/claude-sonnet-4-6", "openai/gpt-5.5"],
    metadataLookup: metadataLookup({
      "anthropic/claude-sonnet-4-6": metadata(["medium", "high"], { api: "anthropic-messages" }),
      "openai/gpt-5.5": metadata(["off", "medium", "high"], { api: "openai-responses" }),
    }),
  });

  expect(compatible.candidateModels).toEqual(["openai/gpt-5.5"]);
});

test("fails before selection when no enabled provider API can carry structured output", () => {
  expect(() =>
    resolveCompatibleCandidates({
      request: BASE_REQUEST,
      requiredCapabilities: ["structured_output"],
      candidateModels: ["anthropic/claude-sonnet-4-6"],
      metadataLookup: metadataLookup({
        "anthropic/claude-sonnet-4-6": metadata(["medium", "high"], { api: "anthropic-messages" }),
      }),
    })
  ).toThrow("Structured output is not supported by any enabled model");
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
