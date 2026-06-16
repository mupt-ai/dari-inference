import { expect, test } from "bun:test";
import { getModel } from "@mupt-ai/pi-ai";

import { buildContext } from "./pi_context";
import { buildOptions } from "./pi_options";
import type { ChatCompletionRequest } from "./types";

const modelFixtures: Record<string, Record<string, unknown>> = {
  "openrouter/google/gemini-3.5-flash": {
    id: "google/gemini-3.5-flash",
    provider: "openrouter",
    api: "openai-completions",
    baseUrl: "https://openrouter.ai/api/v1",
    reasoning: true,
    supportedThinkingLevels: ["off", "minimal", "low", "medium", "high"],
  },
  "openrouter/deepseek/deepseek-v4-pro": {
    id: "deepseek/deepseek-v4-pro",
    provider: "openrouter",
    api: "openai-completions",
    baseUrl: "https://openrouter.ai/api/v1",
    reasoning: true,
    thinkingLevelMap: { minimal: null, low: null, medium: null, high: "high", xhigh: "xhigh" },
    supportedThinkingLevels: ["off", "high", "xhigh"],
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
    supportedThinkingLevels: ["off", "minimal", "low", "medium", "high", "xhigh"],
  },
  "openrouter/anthropic/claude-fable-5": {
    id: "anthropic/claude-fable-5",
    provider: "openrouter",
    api: "openai-completions",
    baseUrl: "https://openrouter.ai/api/v1",
    reasoning: true,
    supportedThinkingLevels: ["off", "minimal", "low", "medium", "high"],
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

test("maps reasoning_effort and OpenRouter reasoning object to Pi reasoning", async () => {
  const lowOptions = buildReasoningOptions(
    "openrouter/google/gemini-3.5-flash",
    requestWithReasoning({ reasoning_effort: "low" })
  );
  expect(lowOptions.reasoning).toBe("low");

  const highOptions = buildReasoningOptions(
    "openrouter/google/gemini-3.5-flash",
    requestWithReasoning({ reasoning: { effort: "high" } })
  );
  expect(highOptions.reasoning).toBe("high");
});

test("defaults reasoning-required models to medium", async () => {
  const options = buildReasoningOptions(
    "openrouter/google/gemini-3.5-flash",
    requestWithReasoning({})
  );

  expect(options.reasoning).toBe("medium");
});

test("defaults Claude Fable 5 to reasoning because providers require it", async () => {
  expect(buildReasoningOptions(
    "anthropic/claude-fable-5",
    requestWithReasoning({})
  ).reasoning).toBe("medium");

  expect(buildReasoningOptions(
    "openrouter/anthropic/claude-fable-5",
    requestWithReasoning({})
  ).reasoning).toBe("medium");
});

test("rejects unsupported or forced-off reasoning before provider execution", async () => {
  expect(() =>
    buildReasoningOptions(
      "openrouter/google/gemini-3.5-flash",
      requestWithReasoning({ reasoning_effort: "off" })
    )
  ).toThrow("because the model requires reasoning");

  expect(() =>
    buildReasoningOptions(
      "openrouter/deepseek/deepseek-v4-pro",
      requestWithReasoning({ reasoning_effort: "low" })
    )
  ).toThrow("Supported values: off, high, xhigh");

  expect(() =>
    buildReasoningOptions(
      "openai/gpt-4.1-mini",
      requestWithReasoning({ reasoning_effort: "low" })
    )
  ).toThrow("Supported values: off");
});

test("explicit off suppresses model defaults", async () => {
  const options = buildReasoningOptions(
    "openai/gpt-5.5-pro",
    requestWithReasoning({ reasoning_effort: "off" })
  );

  expect(options.reasoning).toBeUndefined();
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
  const options = buildModelOptions("openrouter/google/gemini-3.5-flash", {
    model: "dari/routing",
    messages: [{ role: "user", content: "hello" }],
    response_format: format,
  });

  const payload = await (options.onPayload as (payload: unknown) => unknown | Promise<unknown>)({
    model: "google/gemini-3.5-flash",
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
  const openrouter = getModel("openrouter", "anthropic/claude-fable-5");

  expect(anthropic?.contextWindow).toBe(1_000_000);
  expect(openrouter?.contextWindow).toBe(1_000_000);
  expect(anthropic?.cost).toEqual({
    input: 10,
    output: 50,
    cacheRead: 1,
    cacheWrite: 12.5,
  });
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
