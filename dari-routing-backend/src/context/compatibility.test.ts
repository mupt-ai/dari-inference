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

test("omitted reasoning exposes every enabled model/thinking-level pair", () => {
  const compatible = resolveCompatibleCandidates({
    request: BASE_REQUEST,
    requiredCapabilities: [],
    candidateModels: ["openai/gpt-4.1-mini", "openai/gpt-5.5"],
    metadataLookup: metadataLookup({
      "openai/gpt-4.1-mini": metadata(["off"]),
      "openai/gpt-5.5": metadata(["off", "medium", "high"]),
    }),
    modelThinkingLevels: {
      "openai/gpt-4.1-mini": ["off"],
      "openai/gpt-5.5": ["medium", "high"],
    },
  });

  expect(compatible.candidates).toEqual([
    { model: "openai/gpt-4.1-mini", reasoningEffort: "off" },
    { model: "openai/gpt-5.5", reasoningEffort: "medium" },
    { model: "openai/gpt-5.5", reasoningEffort: "high" },
  ]);
});

test("explicit reasoning effort is a hard candidate constraint", () => {
  const compatible = resolveCompatibleCandidates({
    request: { ...BASE_REQUEST, reasoning: { effort: "high" } },
    requiredCapabilities: [],
    candidateModels: ["openai/gpt-4.1-mini", "openai/gpt-5.5"],
    metadataLookup: metadataLookup({
      "openai/gpt-4.1-mini": metadata(["off"]),
      "openai/gpt-5.5": metadata(["off", "medium", "high"]),
    }),
  });

  expect(compatible.candidates).toEqual([
    { model: "openai/gpt-5.5", reasoningEffort: "high" },
  ]);
});

test("router-enabled levels narrow model catalog support", () => {
  const compatible = resolveCompatibleCandidates({
    request: BASE_REQUEST,
    requiredCapabilities: [],
    candidateModels: ["openai/gpt-5.5"],
    metadataLookup: metadataLookup({
      "openai/gpt-5.5": metadata(["off", "low", "medium", "high"]),
    }),
    modelThinkingLevels: { "openai/gpt-5.5": ["low", "high"] },
  });

  expect(compatible.candidates).toEqual([
    { model: "openai/gpt-5.5", reasoningEffort: "low" },
    { model: "openai/gpt-5.5", reasoningEffort: "high" },
  ]);
});

test("router config cannot expose a level unsupported by provider metadata", () => {
  const compatible = resolveCompatibleCandidates({
    request: BASE_REQUEST,
    requiredCapabilities: [],
    candidateModels: ["custom/model"],
    metadataLookup: metadataLookup({
      "custom/model": metadata(["off", "medium"]),
    }),
    modelThinkingLevels: {
      "custom/model": ["off", "low", "medium", "high"],
    },
  });

  expect(compatible.candidates).toEqual([
    { model: "custom/model", reasoningEffort: "off" },
    { model: "custom/model", reasoningEffort: "medium" },
  ]);
});

test("fails before routing when no pair satisfies explicit reasoning", () => {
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

test("forced tool choice removes non-off Anthropic pairs but keeps off", () => {
  const compatible = resolveCompatibleCandidates({
    request: { ...BASE_REQUEST, toolChoice: "required" },
    requiredCapabilities: [],
    candidateModels: ["anthropic/claude-sonnet-4-6", "openai/gpt-5.5"],
    metadataLookup: metadataLookup({
      "anthropic/claude-sonnet-4-6": metadata(
        ["off", "medium", "high"],
        {
          provider: "anthropic",
          api: "anthropic-messages",
          id: "claude-sonnet-4-6",
          reasoning: true,
        },
      ),
      "openai/gpt-5.5": metadata(
        ["off", "medium"],
        {
          provider: "openai",
          api: "openai-responses",
          id: "gpt-5.5",
          reasoning: true,
        },
      ),
    }),
  });

  expect(compatible.candidates).toEqual([
    { model: "anthropic/claude-sonnet-4-6", reasoningEffort: "off" },
    { model: "openai/gpt-5.5", reasoningEffort: "off" },
    { model: "openai/gpt-5.5", reasoningEffort: "medium" },
  ]);
});

test("fails when only non-off Anthropic pairs can serve forced tool choice", () => {
  expect(() =>
    resolveCompatibleCandidates({
      request: {
        ...BASE_REQUEST,
        toolChoice: { kind: "function", name: "read_file" },
      },
      requiredCapabilities: [],
      candidateModels: ["anthropic/claude-sonnet-4-6"],
      metadataLookup: metadataLookup({
        "anthropic/claude-sonnet-4-6": metadata(
          ["medium", "high"],
          {
            provider: "anthropic",
            api: "anthropic-messages",
            id: "claude-sonnet-4-6",
            reasoning: true,
          },
        ),
      }),
    })
  ).toThrow("Forced tool choice is not supported");
});

test("filters text-only candidates when image input is required", () => {
  const compatible = resolveCompatibleCandidates({
    request: BASE_REQUEST,
    requiredCapabilities: ["image_input"],
    candidateModels: ["openai/gpt-5.5", "fireworks/deepseek-v4"],
    metadataLookup: metadataLookup({
      "openai/gpt-5.5": metadata(["off", "medium"], {
        input: ["text", "image"],
      }),
      "fireworks/deepseek-v4": metadata(["off", "medium"], {
        input: ["text"],
      }),
    }),
  });

  expect(compatible.candidates).toEqual([
    { model: "openai/gpt-5.5", reasoningEffort: "off" },
    { model: "openai/gpt-5.5", reasoningEffort: "medium" },
  ]);
});

test("fails before selection when no enabled model accepts image input", () => {
  expect(() =>
    resolveCompatibleCandidates({
      request: BASE_REQUEST,
      requiredCapabilities: ["image_input"],
      candidateModels: ["fireworks/deepseek-v4"],
      metadataLookup: metadataLookup({
        "fireworks/deepseek-v4": metadata(["off", "medium"], {
          input: ["text"],
        }),
      }),
    })
  ).toThrow("Image input is not supported by any enabled model");
});

test("filters provider APIs that cannot carry structured output", () => {
  const compatible = resolveCompatibleCandidates({
    request: BASE_REQUEST,
    requiredCapabilities: ["structured_output"],
    candidateModels: ["anthropic/claude-sonnet-4-6", "openai/gpt-5.5"],
    metadataLookup: metadataLookup({
      "anthropic/claude-sonnet-4-6": metadata(["medium"], {
        api: "anthropic-messages",
      }),
      "openai/gpt-5.5": metadata(["off", "medium"], {
        api: "openai-responses",
      }),
    }),
  });

  expect(compatible.candidates).toEqual([
    { model: "openai/gpt-5.5", reasoningEffort: "off" },
    { model: "openai/gpt-5.5", reasoningEffort: "medium" },
  ]);
});

function metadataLookup(entries: Record<string, ModelRuntimeMetadata>) {
  return (modelId: string) =>
    entries[modelId] ??
    metadata(["off", "minimal", "low", "medium", "high", "xhigh"]);
}

function metadata(
  supportedThinkingLevels: string[],
  model: Record<string, unknown> = { reasoning: false },
): ModelRuntimeMetadata {
  return { model, supportedThinkingLevels };
}
