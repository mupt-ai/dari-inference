import { beforeEach, expect, mock, test } from "bun:test";

import { buildContext } from "./pi_context";
import type { ChatCompletionRequest } from "./types";

let lastOptions: Record<string, unknown> | null;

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
};

mock.module("@mupt-ai/pi-ai", () => ({
  completeSimple: async (_model: Record<string, unknown>, _context: Record<string, unknown>, options: Record<string, unknown>) => {
    lastOptions = options;
    return { stopReason: "stop", content: [{ type: "text", text: "ok" }] };
  },
  streamSimple: () => {
    throw new Error("streamSimple should not be called in pi option tests");
  },
  getModel: (provider: string, id: string) => modelFixtures[`${provider}/${id}`],
  getSupportedThinkingLevels: (model: Record<string, unknown>) => {
    const levels = model.supportedThinkingLevels;
    return Array.isArray(levels) ? levels : ["off"];
  },
}));

const { completeModel } = await import("./pi");

beforeEach(() => {
  lastOptions = null;
});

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
  await completeModel({
    model: "openrouter/google/gemini-3.5-flash",
    apiKey: "sk-test",
    request: requestWithReasoning({ reasoning_effort: "low" }),
  });
  expect(lastOptions?.reasoning).toBe("low");

  await completeModel({
    model: "openrouter/google/gemini-3.5-flash",
    apiKey: "sk-test",
    request: requestWithReasoning({ reasoning: { effort: "high" } }),
  });
  expect(lastOptions?.reasoning).toBe("high");
});

test("defaults reasoning-required models to medium", async () => {
  await completeModel({
    model: "openrouter/google/gemini-3.5-flash",
    apiKey: "sk-test",
    request: requestWithReasoning({}),
  });

  expect(lastOptions?.reasoning).toBe("medium");
});

test("rejects unsupported or forced-off reasoning before provider execution", async () => {
  await expect(
    completeModel({
      model: "openrouter/google/gemini-3.5-flash",
      apiKey: "sk-test",
      request: requestWithReasoning({ reasoning_effort: "off" }),
    }),
  ).rejects.toThrow("because the model requires reasoning");

  await expect(
    completeModel({
      model: "openrouter/deepseek/deepseek-v4-pro",
      apiKey: "sk-test",
      request: requestWithReasoning({ reasoning_effort: "low" }),
    }),
  ).rejects.toThrow("Supported values: off, high, xhigh");

  await expect(
    completeModel({
      model: "openai/gpt-4.1-mini",
      apiKey: "sk-test",
      request: requestWithReasoning({ reasoning_effort: "low" }),
    }),
  ).rejects.toThrow("Supported values: off");
});

test("explicit off suppresses model defaults", async () => {
  await completeModel({
    model: "openai/gpt-5.5-pro",
    apiKey: "sk-test",
    request: requestWithReasoning({ reasoning_effort: "off" }),
  });

  expect(lastOptions?.reasoning).toBeUndefined();
});

function requestWithReasoning(reasoning: Partial<Pick<ChatCompletionRequest, "reasoning" | "reasoning_effort">>): ChatCompletionRequest {
  return {
    model: "dari/routing",
    messages: [{ role: "user", content: "hello" }],
    ...reasoning,
  };
}
