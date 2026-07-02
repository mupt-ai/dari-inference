import { expect, test } from "bun:test";
import { getModel } from "@mupt-ai/pi-ai";

import { buildContext } from "./pi_context";
import { buildOptions } from "./pi_options";
import type { ChatCompletionRequest } from "./types";

// routing.test.ts and server.test.ts mock ./pi at module scope. Bun keeps those
// module mocks process-wide when test files share a worker, so load the real Pi
// adapter through a cache-busted specifier before asserting registry behavior.
const piModulePath = "./pi.ts?actual";
const { modelContextWindow, modelMetadataLookup, modelPricingLookup } = (await import(
  piModulePath
)) as typeof import("./pi");

const modelFixtures: Record<string, Record<string, unknown>> = {
  "baseten/deepseek-ai/DeepSeek-V4-Pro": {
    id: "deepseek-ai/DeepSeek-V4-Pro",
    provider: "baseten",
    api: "openai-completions",
    baseUrl: "https://inference.baseten.co/v1",
    reasoning: true,
    thinkingLevelMap: { low: "low", medium: "medium", high: "high", xhigh: "xhigh" },
    supportedThinkingLevels: ["low", "medium", "high", "xhigh"],
  },
  "baseten/moonshotai/Kimi-K2.6": {
    id: "moonshotai/Kimi-K2.6",
    provider: "baseten",
    api: "openai-completions",
    baseUrl: "https://inference.baseten.co/v1",
    reasoning: true,
    supportedThinkingLevels: ["off", "low", "medium", "high"],
  },
  "baseten/zai-org/GLM-5.2": {
    id: "zai-org/GLM-5.2",
    provider: "baseten",
    api: "openai-completions",
    baseUrl: "https://inference.baseten.co/v1",
    reasoning: true,
    supportedThinkingLevels: ["off", "minimal", "low", "medium", "high"],
  },
  "openai/gpt-5.5-pro": {
    id: "gpt-5.5-pro",
    provider: "openai",
    api: "openai-responses",
    baseUrl: "https://api.openai.com/v1",
    reasoning: true,
    thinkingLevelMap: { off: null, xhigh: "xhigh", minimal: null, low: null },
    supportedThinkingLevels: ["medium", "high", "xhigh"],
  },
  "openai/o3": {
    id: "o3",
    provider: "openai",
    api: "openai-responses",
    baseUrl: "https://api.openai.com/v1",
    reasoning: true,
    supportedThinkingLevels: ["off", "minimal", "low", "medium", "high"],
  },
  "openai/gpt-4.1-mini": {
    id: "gpt-4.1-mini",
    provider: "openai",
    api: "openai-responses",
    baseUrl: "https://api.openai.com/v1",
    reasoning: false,
    supportedThinkingLevels: ["off"],
  },
  "anthropic/claude-fable-5": {
    id: "claude-fable-5",
    provider: "anthropic",
    api: "anthropic-messages",
    baseUrl: "https://api.anthropic.com",
    reasoning: true,
    thinkingLevelMap: { xhigh: "xhigh" },
    supportedThinkingLevels: ["medium", "high", "xhigh"],
  },
};

const piFixture = {
  completeSimple: async () => {
    throw new Error("completeSimple should not be called in pi option tests");
  },
  streamSimple: () => {
    throw new Error("streamSimple should not be called in pi option tests");
  },
  getSupportedThinkingLevels: (model: Record<string, unknown>) => {
    const levels = model.supportedThinkingLevels;
    return Array.isArray(levels) ? levels : ["off"];
  },
};

test("maps developer prompts and data image content without dropping them", () => {
  const context = buildContext({
    model: "dari/routing",
    messages: [
      { role: "system", content: "System prompt." },
      { role: "developer", content: "Developer prompt." },
      {
        role: "user",
        content: [
          { type: "text", text: "look" },
          { type: "image_url", image_url: { url: "data:image/png;base64,aGVsbG8=" } },
        ],
      },
    ],
  });

  expect(context.systemPrompt).toBe("System prompt.\n\nDeveloper prompt.");
  expect(context.messages).toMatchObject([
    {
      role: "user",
      content: [
        { type: "text", text: "look" },
        { type: "image", mimeType: "image/png", data: "aGVsbG8=" },
      ],
    },
  ]);
});

test("maps tool results back to the original function name", () => {
  const context = buildContext({
    model: "dari/routing",
    messages: [
      {
        role: "assistant",
        content: null,
        tool_calls: [
          {
            id: "call_weather",
            type: "function",
            function: { name: "get_weather", arguments: JSON.stringify({ city: "Oakland" }) },
          },
        ],
      },
      { role: "tool", tool_call_id: "call_weather", content: "72 and sunny" },
    ],
  });

  expect(context.messages).toMatchObject([
    {
      role: "assistant",
      content: [{ type: "toolCall", id: "call_weather", name: "get_weather", arguments: { city: "Oakland" } }],
    },
    {
      role: "toolResult",
      toolCallId: "call_weather",
      toolName: "get_weather",
      content: [{ type: "text", text: "72 and sunny" }],
    },
  ]);
});

test("maps reasoning_effort and Baseten reasoning object to Pi reasoning", async () => {
  const lowOptions = buildReasoningOptions(
    "baseten/deepseek-ai/DeepSeek-V4-Pro",
    requestWithReasoning({ reasoning_effort: "low" })
  );
  expect(lowOptions.reasoning).toBe("low");

  const highOptions = buildReasoningOptions(
    "baseten/deepseek-ai/DeepSeek-V4-Pro",
    requestWithReasoning({ reasoning: { effort: "high" } })
  );
  expect(highOptions.reasoning).toBe("high");
});

test("defaults reasoning-required models to medium", async () => {
  const options = buildReasoningOptions(
    "baseten/deepseek-ai/DeepSeek-V4-Pro",
    requestWithReasoning({})
  );

  expect(options.reasoning).toBe("medium");
});

test("defaults Claude Fable 5 to reasoning because direct Anthropic requires it", async () => {
  expect(buildReasoningOptions(
    "anthropic/claude-fable-5",
    requestWithReasoning({})
  ).reasoning).toBe("medium");
});

test("defaults OpenAI Responses models without an off mapping to medium", async () => {
  expect(buildReasoningOptions(
    "openai/gpt-5.5-pro",
    requestWithReasoning({})
  ).reasoning).toBe("medium");
});

test("rejects unsupported or forced-off reasoning before provider execution", async () => {
  expect(() =>
    buildReasoningOptions(
      "baseten/deepseek-ai/DeepSeek-V4-Pro",
      requestWithReasoning({ reasoning_effort: "off" })
    )
  ).toThrow("Supported values: low, medium, high, xhigh");

  expect(() =>
    buildReasoningOptions(
      "baseten/moonshotai/Kimi-K2.6",
      requestWithReasoning({ reasoning_effort: "xhigh" })
    )
  ).toThrow("Supported values: off, low, medium, high");

  expect(() =>
    buildReasoningOptions(
      "openai/gpt-4.1-mini",
      requestWithReasoning({ reasoning_effort: "low" })
    )
  ).toThrow("Supported values: off");
});

test("explicit off is rejected when model metadata does not support off", async () => {
  expect(() => buildReasoningOptions(
    "openai/gpt-5.5-pro",
    requestWithReasoning({ reasoning_effort: "off" })
  )).toThrow("Supported values: medium, high, xhigh");
});

test("rejects undersized Baseten high reasoning completion budgets", () => {
  expect(() =>
    buildReasoningOptions("baseten/zai-org/GLM-5.2", {
      ...requestWithReasoning({ reasoning_effort: "high" }),
      max_completion_tokens: 128,
    })
  ).toThrow("requires max_completion_tokens >= 192");

  expect(() =>
    buildReasoningOptions("baseten/zai-org/GLM-5.2", {
      ...requestWithReasoning({ reasoning_effort: "high" }),
      max_tokens: 128,
    })
  ).toThrow("requires max_tokens >= 192");

  expect(
    buildReasoningOptions("baseten/zai-org/GLM-5.2", {
      ...requestWithReasoning({ reasoning_effort: "high" }),
      max_completion_tokens: 192,
    }).reasoning
  ).toBe("high");
});

test("injects response_format into OpenAI-compatible payloads", async () => {
  const format = {
    type: "json_schema" as const,
    json_schema: {
      name: "routing_decision",
      strict: true,
      schema: {
        type: "object",
        properties: { selected_model: { type: "string" }, reason: { type: "string" } },
        required: ["selected_model", "reason"],
        additionalProperties: false,
      },
    },
  };
  const options = buildModelOptions("baseten/deepseek-ai/DeepSeek-V4-Pro", {
    model: "dari/routing",
    messages: [{ role: "user", content: "hello" }],
    response_format: format,
  });

  const payload = await (options.onPayload as (payload: unknown) => unknown | Promise<unknown>)({
    model: "deepseek-ai/DeepSeek-V4-Pro",
    messages: [],
    stream: true,
  });

  expect(payload).toMatchObject({ response_format: format });
});

test("injects text.format into OpenAI Responses payloads", async () => {
  const format = {
    type: "json_schema" as const,
    json_schema: {
      name: "routing_decision",
      strict: true,
      schema: {
        type: "object",
        properties: { selected_model: { type: "string" }, reason: { type: "string" } },
        required: ["selected_model", "reason"],
        additionalProperties: false,
      },
    },
  };
  const options = buildModelOptions("openai/gpt-4.1-mini", {
    model: "dari/routing",
    messages: [{ role: "user", content: "hello" }],
    response_format: format,
  });

  const payload = await (options.onPayload as (payload: unknown) => unknown | Promise<unknown>)({
    model: "gpt-4.1-mini",
    input: [],
    stream: true,
    text: { verbosity: "low" },
  });

  expect(payload).toMatchObject({
    text: {
      verbosity: "low",
      format: {
        name: "routing_decision",
        strict: true,
        type: "json_schema",
        schema: format.json_schema.schema,
      },
    },
  });
});

test("Claude Fable 5 is available in the Pi model registry", () => {
  const anthropic = getModel("anthropic", "claude-fable-5");

  expect(anthropic?.contextWindow).toBe(1_000_000);
  expect(anthropic?.cost).toEqual({
    input: 10,
    output: 50,
    cacheRead: 1,
    cacheWrite: 12.5,
  });
});

test("Baseten metadata overrides missing or stale Pi registry entries", async () => {
  expect(await modelContextWindow("baseten/moonshotai/Kimi-K2.7-Code")).toBe(262000);

  const pricing = await modelPricingLookup();
  expect(pricing("baseten/moonshotai/Kimi-K2.7-Code")).toEqual({
    input: 0.95,
    output: 4,
    cacheRead: 0.16,
    cacheWrite: 0,
  });

  const metadata = await modelMetadataLookup();
  expect(metadata("baseten/deepseek-ai/DeepSeek-V4-Pro").supportedThinkingLevels).toEqual([
    "low",
    "medium",
    "high",
    "xhigh",
  ]);
  expect(metadata("anthropic/claude-fable-5").supportedThinkingLevels).toEqual([
    "medium",
    "high",
    "xhigh",
  ]);
});

test("Fireworks GLM metadata is available to routing", async () => {
  expect(await modelContextWindow("fireworks/glm-5p2")).toBe(1_000_000);
  expect(await modelContextWindow("fireworks/accounts/fireworks/models/glm-5p2")).toBe(1_000_000);

  const pricing = await modelPricingLookup();
  expect(pricing("fireworks/glm-5p2")).toEqual({
    input: 1.4,
    output: 4.4,
    cacheRead: 0.26,
    cacheWrite: 0,
  });

  const metadata = await modelMetadataLookup();
  expect(metadata("fireworks/glm-5p2").model).toMatchObject({
    id: "accounts/fireworks/models/glm-5p2",
    provider: "fireworks",
    api: "openai-completions",
    baseUrl: "https://api.fireworks.ai/inference/v1",
  });
  expect(metadata("fireworks/glm-5p2").supportedThinkingLevels).toEqual([
    "off",
    "minimal",
    "low",
    "medium",
    "high",
  ]);
});

function buildReasoningOptions(
  selectedModel: string,
  request: ChatCompletionRequest
): Record<string, unknown> {
  return buildModelOptions(selectedModel, request);
}

function buildModelOptions(
  selectedModel: string,
  request: ChatCompletionRequest
): Record<string, unknown> {
  return buildOptions(
    request,
    "sk-test",
    selectedModel,
    modelFixtures[selectedModel],
    piFixture
  );
}

function requestWithReasoning(reasoning: Partial<Pick<ChatCompletionRequest, "reasoning" | "reasoning_effort">>): ChatCompletionRequest {
  return {
    model: "dari/routing",
    messages: [{ role: "user", content: "hello" }],
    ...reasoning,
  };
}
