import type { ChatCompletionRequest } from "@dari/router-core";
import { expect, test } from "bun:test";
import {
  clampThinkingLevel,
  getSupportedThinkingLevels as getPiSupportedThinkingLevels,
} from "@mupt-ai/pi-ai";
import {
  completeSimple as completePiSimple,
  getModel,
  getSupportedThinkingLevels as getCompatSupportedThinkingLevels,
  streamSimple as streamPiSimple,
} from "@mupt-ai/pi-ai/compat";

import { chatCompletionsToInteraction } from "../protocol/input/chat_completions";
import { anthropicMessagesToInteraction } from "../protocol/input/anthropic_messages";
import { openAIResponsesToInteraction } from "../protocol/input/openai_responses";
import { buildContext } from "./pi_context";
import { buildOptions, supportedThinkingLevels } from "./pi_options";
import type { ResolvedRouterModelConfig } from "../types";

// routing.test.ts and server.test.ts mock ./pi at module scope. Bun keeps those
// module mocks process-wide when test files share a worker, so load the real Pi
// adapter through a cache-busted specifier before asserting registry behavior.
const piModulePath = "./pi.ts?actual";
const { buildModel, completeProviderEventStream, modelContextWindow, modelMetadataLookup } =
  (await import(piModulePath)) as typeof import("./pi");

const modelFixtures: Record<string, Record<string, unknown>> = {
  "fireworks/deepseek-ai/DeepSeek-V4-Pro": {
    id: "deepseek-ai/DeepSeek-V4-Pro",
    provider: "fireworks",
    api: "openai-completions",
    baseUrl: "https://inference.fireworks.co/v1",
    reasoning: true,
    thinkingLevelMap: { high: "high", max: "max" },
    supportedThinkingLevels: ["off", "high", "max"],
    defaultThinkingLevel: "high",
  },
  "fireworks/deepseek-ai/DeepSeek-V4-Flash-0731": {
    id: "deepseek-ai/DeepSeek-V4-Flash-0731",
    provider: "fireworks",
    api: "openai-completions",
    baseUrl: "https://inference.fireworks.co/v1",
    reasoning: true,
    thinkingLevelMap: { high: "high", max: "max" },
    supportedThinkingLevels: ["off", "high", "max"],
    defaultThinkingLevel: "high",
  },
  "fireworks/moonshotai/Kimi-K2.6": {
    id: "moonshotai/Kimi-K2.6",
    provider: "fireworks",
    api: "openai-completions",
    baseUrl: "https://inference.fireworks.co/v1",
    reasoning: true,
    supportedThinkingLevels: ["off"],
  },
  "fireworks/zai-org/GLM-5.2": {
    id: "zai-org/GLM-5.2",
    provider: "fireworks",
    api: "openai-completions",
    baseUrl: "https://inference.fireworks.co/v1",
    reasoning: true,
    thinkingLevelMap: { off: "none", max: "max" },
    supportedThinkingLevels: ["off", "high", "max"],
    defaultThinkingLevel: "max",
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
  "openai/gpt-5.6-sol": {
    id: "gpt-5.6-sol",
    provider: "openai-codex",
    api: "openai-codex-responses",
    baseUrl: "https://chatgpt.com/backend-api",
    reasoning: true,
    supportedThinkingLevels: ["off", "high"],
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
  "openai/gpt-5.6-terra": {
    id: "gpt-5.6-terra",
    provider: "openai",
    api: "openai-responses",
    baseUrl: "https://api.openai.com/v1",
    reasoning: true,
    supportedThinkingLevels: ["off", "low", "medium", "high", "xhigh", "max"],
    defaultThinkingLevel: "medium",
  },
  "anthropic/claude-fable-5": {
    id: "claude-fable-5",
    provider: "anthropic",
    api: "anthropic-messages",
    baseUrl: "https://api.anthropic.com",
    reasoning: true,
    thinkingLevelMap: { xhigh: "xhigh", max: "max" },
    supportedThinkingLevels: ["low", "medium", "high", "xhigh", "max"],
    defaultThinkingLevel: "high",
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

const OPENAI_TARGET = { provider: "openai", api: "openai-responses", model: "gpt-4.1-mini" };

test("Pi compatibility entrypoint exposes the runtime adapter surface", () => {
  expect(typeof completePiSimple).toBe("function");
  expect(typeof streamPiSimple).toBe("function");
  expect(typeof getModel).toBe("function");
  expect(typeof getCompatSupportedThinkingLevels).toBe("function");
});

test("rebuilds omitted terminal output from completed provider events", async () => {
  const search = { type: "web_search_call", id: "ws_1", status: "completed" };
  const message = {
    type: "message",
    id: "msg_1",
    role: "assistant",
    status: "completed",
    content: [{ type: "output_text", text: "Search answer.", annotations: [] }],
  };
  const completed = await completeProviderEventStream(providerEvents([
    {
      type: "provider_event",
      event: { type: "response.output_item.done", output_index: 0, item: search },
    },
    {
      type: "provider_event",
      event: { type: "response.output_item.done", output_index: 1, item: message },
    },
    {
      type: "provider_event",
      event: {
        type: "response.completed",
        response: { id: "resp_1", status: "completed", output: [] },
      },
    },
    {
      type: "done",
      message: { content: [{ type: "text", text: "Search answer." }], stopReason: "stop" },
    },
  ]));

  expect(completed.providerResponse).toMatchObject({ output: [search, message] });
});

test("maps developer prompts and data image content without dropping them", () => {
  const context = buildTestContext({
    model: "dari/routing",
    messages: [
      { role: "system", content: "System prompt." },
      { role: "developer", content: "Developer prompt." },
      {
        role: "user",
        content: [
          { type: "text", text: "look" },
          { type: "image_url", image_url: { url: "data:image/png;charset=utf-8;base64,aGVsbG8=" } },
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

test("restores canonical image detail after Pi lowers OpenAI image payloads", () => {
  const imageUrl = "data:image/png;base64,aGVsbG8=";
  const options = buildModelOptions("openai/gpt-4.1-mini", {
    model: "dari/routing",
    messages: [
      {
        role: "user",
        content: [
          { type: "image_url", image_url: { url: imageUrl, detail: "high" } },
          { type: "image_url", image_url: { url: imageUrl, detail: "low" } },
        ],
      },
    ],
  });
  const payload = (options.onPayload as (payload: unknown) => unknown)({
    input: [
      {
        role: "user",
        content: [
          { type: "input_image", image_url: imageUrl, detail: "auto" },
          { type: "input_image", image_url: imageUrl, detail: "auto" },
        ],
      },
    ],
  });

  expect(payload).toEqual({
    input: [
      {
        role: "user",
        content: [
          { type: "input_image", image_url: imageUrl, detail: "high" },
          { type: "input_image", image_url: imageUrl, detail: "low" },
        ],
      },
    ],
  });
});

test("maps tool results back to the original function name", () => {
  const context = buildTestContext({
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

test("preserves empty Chat user and assistant messages at the Pi boundary", () => {
  const context = buildTestContext({
    model: "dari/routing",
    messages: [
      { role: "user", content: null },
      { role: "assistant" },
    ],
  });

  expect(context.messages).toMatchObject([
    { role: "user", content: "" },
    { role: "assistant", content: [{ type: "text", text: "" }] },
  ]);
});

test("maps reasoning_effort to Pi reasoning", async () => {
  const highOptions = buildReasoningOptions(
    "fireworks/deepseek-ai/DeepSeek-V4-Pro",
    requestWithReasoning({ reasoning_effort: "high" })
  );
  expect(highOptions.reasoning).toBe("high");

  const maxOptions = buildReasoningOptions(
    "fireworks/deepseek-ai/DeepSeek-V4-Pro",
    requestWithReasoning({ reasoning_effort: "max" })
  );
  expect(maxOptions.reasoning).toBe("max");

  const openAIMaxOptions = buildReasoningOptions(
    "openai/gpt-5.6-terra",
    requestWithReasoning({ reasoning_effort: "max" })
  );
  expect(openAIMaxOptions.reasoning).toBe("max");
});

test("uses the cataloged provider default when reasoning is omitted", async () => {
  const options = buildReasoningOptions(
    "fireworks/deepseek-ai/DeepSeek-V4-Pro",
    requestWithReasoning({})
  );
  expect(options.reasoning).toBe("high");

  expect(buildReasoningOptions(
    "fireworks/zai-org/GLM-5.2",
    requestWithReasoning({})
  ).reasoning).toBe("max");

  const defaultOff = buildOptions(
    chatCompletionsToInteraction(requestWithReasoning({})),
    "sk-test",
    "anthropic/claude-opus-4-8",
    {
      api: "anthropic-messages",
      reasoning: true,
      supportedThinkingLevels: ["off", "low", "medium", "high", "xhigh", "max"],
      defaultThinkingLevel: "off",
    },
    piFixture,
  );
  expect(defaultOff.reasoning).toBeUndefined();

  // Non-reasoning models (only "off" supported) keep omitting the field.
  expect(buildReasoningOptions(
    "openai/gpt-4.1-mini",
    requestWithReasoning({})
  ).reasoning).toBeUndefined();
});

test("effective off injects wire none for models that keep thinking when the field is omitted", async () => {
  const options = buildReasoningOptions(
    "fireworks/deepseek-ai/DeepSeek-V4-Pro",
    requestWithReasoning({ reasoning_effort: "off" })
  );
  expect(options.reasoning).toBeUndefined();
  const onPayload = options.onPayload as (payload: unknown) => unknown;
  expect(typeof onPayload).toBe("function");
  expect(onPayload({ model: "deepseek" })).toEqual({ model: "deepseek", reasoning_effort: "none" });

  const defaultOff = buildOptions(
    chatCompletionsToInteraction(requestWithReasoning({})),
    "sk-test",
    "fireworks/deepseek-ai/DeepSeek-V4-Pro",
    {
      api: "openai-completions",
      reasoning: true,
      supportedThinkingLevels: ["off", "high", "max"],
      defaultThinkingLevel: "off",
    },
    piFixture,
  );
  expect(defaultOff.reasoning).toBeUndefined();
  const defaultOnPayload = defaultOff.onPayload as (payload: unknown) => unknown;
  expect(typeof defaultOnPayload).toBe("function");
  expect(defaultOnPayload({ model: "deepseek" })).toEqual({
    model: "deepseek",
    reasoning_effort: "none",
  });

  // GLM's Pi registry maps off to wire "none", so no app-level patch is needed.
  const glm = buildReasoningOptions(
    "fireworks/zai-org/GLM-5.2",
    requestWithReasoning({ reasoning_effort: "off" })
  );
  expect(glm.reasoning).toBeUndefined();
  expect(glm.onPayload).toBeUndefined();

  // DeepSeek V4 Flash 0731 is not in the Pi registry, so its off must be
  // injected as provider reasoning_effort "none" just like Flash/Pro.
  const flash0731 = buildReasoningOptions(
    "fireworks/deepseek-ai/DeepSeek-V4-Flash-0731",
    requestWithReasoning({ reasoning_effort: "off" })
  );
  expect(flash0731.reasoning).toBeUndefined();
  const flash0731OnPayload = flash0731.onPayload as (payload: unknown) => unknown;
  expect(typeof flash0731OnPayload).toBe("function");
  expect(flash0731OnPayload({ model: "deepseek-v4-flash-0731" })).toEqual({
    model: "deepseek-v4-flash-0731",
    reasoning_effort: "none",
  });
});

test("defaults Claude Fable 5 to reasoning because direct Anthropic requires it", async () => {
  expect(buildReasoningOptions(
    "anthropic/claude-fable-5",
    requestWithReasoning({})
  ).reasoning).toBe("high");
});

test("preserves disabled Anthropic thinking alongside output effort", () => {
  const request = anthropicMessagesToInteraction({
    model: "dari/routing",
    max_tokens: 4096,
    thinking: { type: "disabled" },
    output_config: { effort: "high" },
    messages: [{ role: "user", content: "hello" }],
  });
  const options = buildOptions(
    request,
    "sk-test",
    "anthropic/claude-fable-5",
    modelFixtures["anthropic/claude-fable-5"],
    piFixture,
  );

  expect(options.reasoning).toBe("high");
  expect((options.onPayload as (payload: unknown) => unknown)({
    thinking: { type: "adaptive", display: "summarized" },
    output_config: { effort: "high" },
  })).toEqual({
    thinking: { type: "disabled" },
    output_config: { effort: "high" },
  });
});

test("defaults OpenAI Responses models without an off mapping to medium", async () => {
  expect(buildReasoningOptions(
    "openai/gpt-5.5-pro",
    requestWithReasoning({})
  ).reasoning).toBe("medium");
});

test("rejects unsupported reasoning before provider execution", async () => {
  expect(buildReasoningOptions(
    "fireworks/deepseek-ai/DeepSeek-V4-Pro",
    requestWithReasoning({ reasoning_effort: "off" })
  ).reasoning).toBeUndefined();

  expect(() =>
    buildReasoningOptions(
      "fireworks/moonshotai/Kimi-K2.6",
      requestWithReasoning({ reasoning_effort: "xhigh" })
    )
  ).toThrow("Supported values: off");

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

test("unknown reasoning metadata falls back to off only", () => {
  expect(supportedThinkingLevels({ reasoning: true }, {})).toEqual(["off"]);
});

test("null catalog levels defer to known metadata and keep unknown custom models permissive", () => {
  const registeredPi = {
    ...piFixture,
    getModel: (provider: string, id: string) => modelFixtures[`${provider}/${id}`],
  };
  const registeredConfig: ResolvedRouterModelConfig = {
    provider: "openai",
    native_model_id: "gpt-5.5-pro",
    api: "openai-responses",
    base_url: "https://api.openai.com/v1",
    supported_thinking_levels: null,
    supports_managed_key: true,
    cost: { input: 1, output: 2 },
  };
  const registered = buildModel(
    registeredPi,
    "openai/gpt-5.5-pro",
    null,
    registeredConfig
  );
  expect(
    getPiSupportedThinkingLevels(
      registered as unknown as Parameters<typeof getPiSupportedThinkingLevels>[0]
    )
  ).toEqual(["medium", "high", "xhigh"]);

  const customConfig: ResolvedRouterModelConfig = {
    provider: "acme",
    native_model_id: "reasoner-v1",
    api: "openai-completions",
    base_url: "https://llm.acme.example/v1",
    supported_thinking_levels: null,
    supports_managed_key: false,
    cost: { input: 1, output: 2 },
  };
  const custom = buildModel(piFixture, "acme/reasoner-v1", null, customConfig);
  const customPiModel = custom as unknown as Parameters<
    typeof getPiSupportedThinkingLevels
  >[0];
  expect(getPiSupportedThinkingLevels(customPiModel)).toEqual([
    "off",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
  ]);
  expect(clampThinkingLevel(customPiModel, "max")).toBe("max");
  expect(
    buildOptions(
      chatCompletionsToInteraction(requestWithReasoning({ reasoning_effort: "max" })),
      "sk-acme",
      "acme/reasoner-v1",
      custom,
      piFixture,
    ).reasoning
  ).toBe("max");
});

test("builds OpenAI subscription models with the Codex Responses transport", () => {
  const config: ResolvedRouterModelConfig = {
    provider: "openai-codex",
    native_model_id: "gpt-4.1-mini",
    api: "openai-codex-responses",
    base_url: "https://chatgpt.com/backend-api",
    supported_thinking_levels: ["medium", "high"],
    supports_managed_key: true,
    cost: { input: 1, output: 2 },
  };

  expect(buildModel(piFixture, "openai/gpt-4.1-mini", null, config)).toMatchObject({
    id: "gpt-4.1-mini",
    provider: "openai-codex",
    api: "openai-codex-responses",
    baseUrl: "https://chatgpt.com/backend-api",
  });
});

test("passes Fireworks reasoning without provider-specific token budget guards", () => {
  expect(
    buildReasoningOptions("fireworks/zai-org/GLM-5.2", {
      ...requestWithReasoning({ reasoning_effort: "high" }),
      max_completion_tokens: 128,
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
  const options = buildModelOptions("fireworks/deepseek-ai/DeepSeek-V4-Pro", {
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

test("injects output_config.format into Anthropic Messages payloads", async () => {
  const format = {
    type: "json_schema" as const,
    json_schema: {
      name: "routing_decision",
      strict: true,
      schema: {
        type: "object",
        properties: { selected_model: { type: "string" } },
        required: ["selected_model"],
        additionalProperties: false,
      },
    },
  };
  const options = buildModelOptions("anthropic/claude-fable-5", {
    model: "dari/routing",
    messages: [{ role: "user", content: "hello" }],
    response_format: format,
  });

  const payload = await (options.onPayload as (payload: unknown) => unknown | Promise<unknown>)({
    model: "claude-fable-5",
    messages: [],
    stream: true,
    output_config: { effort: "high" },
  });

  expect(payload).toMatchObject({
    output_config: {
      effort: "high",
      format: {
        type: "json_schema",
        schema: format.json_schema.schema,
      },
    },
  });
});

test("requests OpenAI priority processing without double-applying premium rates", () => {
  const config: ResolvedRouterModelConfig = {
    provider: "openai",
    native_model_id: "gpt-5.6-terra",
    api: "openai-responses",
    base_url: "https://api.openai.com/v1",
    context_window: 1_050_000,
    supported_thinking_levels: ["off", "low", "medium", "high", "xhigh", "max"],
    supports_managed_key: true,
    cost: { input: 2.5, output: 15, cached_input: 0.25, cache_write: 3.125 },
    fast_mode: true,
    fast_mode_cost: { input: 5, output: 30, cached_input: 0.5, cache_write: 6.25 },
  };
  const model = buildModel(
    piFixture,
    "openai/gpt-5.6-terra",
    { input: 5, output: 30, cacheRead: 0.5, cacheWrite: 6.25 },
    config,
  );
  const options = buildOptions(
    chatCompletionsToInteraction(requestWithReasoning({ reasoning_effort: "high" })),
    "sk-test",
    "openai/gpt-5.6-terra",
    model,
    piFixture,
  );

  expect(model.fastMode).toBe(true);
  expect(model.cost).toEqual({
    input: 2.5,
    output: 15,
    cacheRead: 0.25,
    cacheWrite: 3.125,
  });
  expect(options.serviceTier).toBe("priority");
  expect((options.onPayload as (payload: unknown) => unknown)({ model: "gpt-5.6-terra" })).toEqual({
    model: "gpt-5.6-terra",
    service_tier: "priority",
  });
});

test("requests OpenAI priority processing for compatible completions APIs", () => {
  const config: ResolvedRouterModelConfig = {
    provider: "openai",
    native_model_id: "gpt-fast-compatible",
    api: "openai-completions",
    base_url: "https://api.openai.com/v1",
    supports_managed_key: true,
    cost: { input: 1, output: 4 },
    fast_mode: true,
    fast_mode_cost: { input: 2, output: 8 },
  };
  const premium = { input: 2, output: 8, cacheRead: 2, cacheWrite: 2 };
  const model = buildModel(piFixture, "openai/gpt-fast-compatible", premium, config);
  const options = buildOptions(
    chatCompletionsToInteraction(requestWithReasoning({})),
    "sk-test",
    "openai/gpt-fast-compatible",
    model,
    piFixture,
  );

  expect(model.cost).toEqual(premium);
  expect((options.onPayload as (payload: unknown) => unknown)({ model: "gpt-fast-compatible" })).toEqual({
    model: "gpt-fast-compatible",
    service_tier: "priority",
  });
});

test("requests Anthropic Fast Mode and uses its explicit premium rates", () => {
  const config: ResolvedRouterModelConfig = {
    provider: "anthropic",
    native_model_id: "claude-opus-4-8",
    api: "anthropic-messages",
    base_url: "https://api.anthropic.com",
    context_window: 1_000_000,
    supported_thinking_levels: ["off", "low", "medium", "high", "xhigh"],
    supports_managed_key: true,
    cost: { input: 5, output: 25, cached_input: 0.5, cache_write: 6.25 },
    fast_mode: true,
    fast_mode_cost: { input: 10, output: 50, cached_input: 1, cache_write: 12.5 },
  };
  const model = buildModel(piFixture, "anthropic/claude-opus-4-8", null, config);
  const options = buildOptions(
    chatCompletionsToInteraction(requestWithReasoning({ reasoning_effort: "high" })),
    "sk-test",
    "anthropic/claude-opus-4-8",
    model,
    piFixture,
  );

  expect(model.fastMode).toBe(true);
  expect(model.cost).toEqual({
    input: 10,
    output: 50,
    cacheRead: 1,
    cacheWrite: 12.5,
  });
  expect(options.headers).toEqual({
    "anthropic-beta": "fast-mode-2026-02-01",
  });
  expect((options.onPayload as (payload: unknown) => unknown)({ model: "claude-opus-4-8" })).toEqual({
    model: "claude-opus-4-8",
    speed: "fast",
  });
});

test("lowers portable tool choice and parallel-call controls at the provider boundary", () => {
  const openai = buildModelOptions("openai/gpt-4.1-mini", {
    model: "dari/routing",
    messages: [{ role: "user", content: "hello" }],
    tool_choice: { type: "function", function: { name: "read_file" } },
    parallel_tool_calls: false,
  });
  expect((openai.onPayload as (payload: unknown) => unknown)({ input: [] })).toEqual({
    input: [],
    tool_choice: { type: "function", name: "read_file" },
    parallel_tool_calls: false,
  });

  const anthropic = buildModelOptions("anthropic/claude-fable-5", {
    model: "dari/routing",
    messages: [{ role: "user", content: "hello" }],
    parallel_tool_calls: false,
  });
  expect((anthropic.onPayload as (payload: unknown) => unknown)({})).toEqual({
    tool_choice: { type: "auto", disable_parallel_tool_use: true },
  });

  const anthropicNone = buildModelOptions("anthropic/claude-fable-5", {
    model: "dari/routing",
    messages: [{ role: "user", content: "hello" }],
    tool_choice: "none",
    parallel_tool_calls: false,
  });
  expect((anthropicNone.onPayload as (payload: unknown) => unknown)({})).toEqual({
    tool_choice: { type: "none" },
  });
});

test("lowers custom tool choices to the provider-visible emulated function kind", () => {
  const options = buildOptions(
    openAIResponsesToInteraction({
      model: "dari/routing",
      input: "apply this patch",
      tools: [{ type: "custom", name: "apply_patch" }],
      tool_choice: { type: "custom", name: "apply_patch" },
    }),
    "sk-test",
    "openai/gpt-4.1-mini",
    modelFixtures["openai/gpt-4.1-mini"],
    piFixture
  );
  const declaredTool = { type: "function", name: "apply_patch" };

  expect((options.onPayload as (payload: unknown) => unknown)({
    input: [],
    tools: [declaredTool],
  })).toEqual({
    input: [],
    tools: [declaredTool],
    tool_choice: { type: "function", name: "apply_patch" },
  });
});

test("injects hosted web search into API and subscription Responses payloads", async () => {
  const request = openAIResponsesToInteraction({
    model: "dari/routing",
    input: "Search the OpenAI docs.",
    tools: [
      { type: "function", name: "exec_command", parameters: { type: "object" } },
      {
        type: "web_search",
        search_context_size: "high",
        filters: { allowed_domains: ["openai.com"] },
      },
    ],
    tool_choice: { type: "web_search" },
  });
  for (const selectedModel of ["openai/gpt-4.1-mini", "openai/gpt-5.6-sol"]) {
    const options = buildOptions(
      request,
      "sk-test",
      selectedModel,
      modelFixtures[selectedModel],
      piFixture,
    );

    expect(options.emitProviderEvents).toBe(true);
    const payload = await (options.onPayload as (value: unknown) => unknown | Promise<unknown>)({
      input: [],
      tools: [{ type: "function", name: "exec_command", parameters: { type: "object" } }],
    });
    expect(payload).toEqual({
      input: [],
      tools: [
        { type: "function", name: "exec_command", parameters: { type: "object" } },
        {
          type: "web_search",
          search_context_size: "high",
          filters: { allowed_domains: ["openai.com"] },
        },
      ],
      tool_choice: { type: "web_search" },
    });
  }
});

test("emits provider events for implicit hosted search requirements", () => {
  const historyRequest = openAIResponsesToInteraction({
    model: "dari/routing",
    input: [
      {
        type: "web_search_call",
        id: "ws_prior",
        status: "completed",
        action: { type: "search", query: "prior result" },
      },
      { role: "user", content: [{ type: "input_text", text: "Continue." }] },
    ],
  });
  const choiceRequest = openAIResponsesToInteraction({
    model: "dari/routing",
    input: "Search now.",
    tool_choice: { type: "web_search" },
  });

  const targets = [
    ["openai/gpt-4.1-mini", modelFixtures["openai/gpt-4.1-mini"]],
    ["azure/gpt-4.1-mini", {
      id: "gpt-4.1-mini",
      provider: "azure",
      api: "azure-openai-responses",
      reasoning: false,
      supportedThinkingLevels: ["off"],
    }],
    ["openai/gpt-5.6-sol", modelFixtures["openai/gpt-5.6-sol"]],
  ] as const;
  for (const request of [historyRequest, choiceRequest]) {
    for (const [selectedModel, model] of targets) {
      const options = buildOptions(request, "sk-test", selectedModel, model, piFixture);
      expect(options.emitProviderEvents).toBe(true);
    }
  }
});

test("preserves strict tool declarations in OpenAI provider payloads", () => {
  const responses = buildModelOptions("openai/gpt-4.1-mini", {
    model: "dari/routing",
    messages: [{ role: "user", content: "hello" }],
    tools: [
      {
        type: "function",
        function: {
          name: "read_file",
          parameters: { type: "object" },
          strict: true,
        },
      },
    ],
  });
  expect((responses.onPayload as (payload: unknown) => unknown)({
    tools: [{ type: "function", name: "read_file", parameters: { type: "object" }, strict: false }],
  })).toEqual({
    tools: [{ type: "function", name: "read_file", parameters: { type: "object" }, strict: true }],
  });

  const completions = buildModelOptions("fireworks/deepseek-ai/DeepSeek-V4-Pro", {
    model: "dari/routing",
    messages: [{ role: "user", content: "hello" }],
    tools: [
      {
        type: "function",
        function: {
          name: "read_file",
          parameters: { type: "object" },
          strict: true,
        },
      },
    ],
  });
  expect((completions.onPayload as (payload: unknown) => unknown)({
    tools: [{ type: "function", function: { name: "read_file", parameters: { type: "object" }, strict: false } }],
  })).toEqual({
    tools: [{ type: "function", function: { name: "read_file", parameters: { type: "object" }, strict: true } }],
  });

  const anthropic = buildModelOptions("anthropic/claude-fable-5", {
    model: "dari/routing",
    messages: [{ role: "user", content: "hello" }],
    tools: [
      {
        type: "function",
        function: {
          name: "read_file",
          parameters: {
            type: "object",
            properties: { path: { type: "string" } },
            required: ["path"],
          },
          strict: true,
        },
      },
    ],
  });
  expect((anthropic.onPayload as (payload: unknown) => unknown)({
    tools: [{ name: "read_file", input_schema: { type: "object" } }],
  })).toEqual({
    tools: [
      {
        name: "read_file",
        input_schema: {
          type: "object",
          properties: { path: { type: "string" } },
          required: ["path"],
        },
        strict: true,
      },
    ],
  });
});

test("anthropic strict tools patch preserves Pi's defer_loading placement", () => {
  const parameters = { type: "object", properties: { city: { type: "string" } } };
  const options = buildOptions(
    {
      sourceProtocol: "anthropic_messages",
      model: "dari/routing",
      items: [],
      generation: {},
      stream: true,
      tools: [
        { kind: "function", name: "deferred_tool", parameters, deferLoading: true },
        { kind: "function", name: "force_loaded_tool", parameters, deferLoading: true },
      ],
    },
    "sk-test",
    "anthropic/claude-fable-5",
    modelFixtures["anthropic/claude-fable-5"],
    piFixture
  );

  // Pi placed one tool in the deferred batch and force-loaded the other; the
  // patch must not re-add defer_loading from the interaction definition.
  expect((options.onPayload as (payload: unknown) => unknown)({
    tools: [
      { name: "force_loaded_tool", input_schema: { type: "object" } },
      { name: "deferred_tool", input_schema: { type: "object" }, defer_loading: true },
    ],
  })).toEqual({
    tools: [
      { name: "force_loaded_tool", input_schema: parameters },
      { name: "deferred_tool", input_schema: parameters, defer_loading: true },
    ],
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

test("Claude Sonnet 5 is available in the Pi model registry", () => {
  const anthropic = getModel("anthropic", "claude-sonnet-5");

  expect(anthropic?.contextWindow).toBe(1_000_000);
  expect(anthropic?.maxTokens).toBe(128_000);
  expect(anthropic?.cost).toEqual({
    input: 2,
    output: 10,
    cacheRead: 0.2,
    cacheWrite: 2.5,
  });
  expect(getCompatSupportedThinkingLevels(anthropic)).toEqual([
    "off",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
  ]);
});

test("unknown Fireworks registry metadata is not invented", async () => {
  expect(await modelContextWindow("fireworks/acme/custom-model")).toBeNull();
});

test("resolved model config overrides Pi registry execution metadata", () => {
  const pi = {
    ...piFixture,
    getModel: () => ({
      id: "accounts/fireworks/models/deepseek-v4-pro",
      provider: "fireworks",
      api: "anthropic-messages",
      baseUrl: "https://api.fireworks.ai/inference",
      cost: { input: 999, output: 999, cacheRead: 0, cacheWrite: 0 },
      contextWindow: 1_000_000,
    }),
  };
  const config: ResolvedRouterModelConfig = {
    provider: "fireworks",
    native_model_id: "accounts/fireworks/models/deepseek-v4-pro",
    api: "openai-completions",
    base_url: "https://api.fireworks.ai/inference/v1",
    context_window: 131_000,
    supports_managed_key: true,
    cost: { input: 1.74, output: 3.48, cached_input: 0.145, cache_write: 0 },
  };

  const model = buildModel(
    pi,
    "fireworks/deepseek-ai/DeepSeek-V4-Pro",
    { input: 1.74, output: 3.48, cacheRead: 0.145, cacheWrite: 0 },
    config
  );

  expect(model.id).toBe("accounts/fireworks/models/deepseek-v4-pro");
  expect(model.api).toBe("openai-completions");
  expect(model.baseUrl).toBe("https://api.fireworks.ai/inference/v1");
  expect(model.cost).toEqual({ input: 1.74, output: 3.48, cacheRead: 0.145, cacheWrite: 0 });
  expect(model.contextWindow).toBe(131_000);
});

test("builds Claude Opus 5 from resolved catalog metadata without Pi registry support", () => {
  const config: ResolvedRouterModelConfig = {
    provider: "anthropic",
    native_model_id: "claude-opus-5",
    api: "anthropic-messages",
    base_url: "https://api.anthropic.com",
    context_window: 1_000_000,
    max_output_tokens: 128_000,
    supported_thinking_levels: ["off", "low", "medium", "high", "xhigh", "max"],
    default_thinking_level: "high",
    supports_managed_key: true,
    fast_mode: true,
    fast_mode_cost: { input: 10, output: 50, cached_input: 1, cache_write: 12.5 },
    cost: { input: 5, output: 25, cached_input: 0.5, cache_write: 6.25 },
  };

  const model = buildModel(piFixture, "anthropic/claude-opus-5", null, config);

  expect(model).toMatchObject({
    id: "claude-opus-5",
    name: "claude-opus-5",
    provider: "anthropic",
    api: "anthropic-messages",
    baseUrl: "https://api.anthropic.com",
    reasoning: true,
    contextWindow: 1_000_000,
    maxTokens: 128_000,
    compat: { forceAdaptiveThinking: true },
    defaultThinkingLevel: "high",
    supportedThinkingLevels: ["off", "low", "medium", "high", "xhigh", "max"],
    cost: { input: 10, output: 50, cacheRead: 1, cacheWrite: 12.5 },
    fastMode: true,
  });
});

test("builds Meta Muse Spark from resolved catalog metadata without Pi registry support", () => {
  const config: ResolvedRouterModelConfig = {
    provider: "meta",
    native_model_id: "muse-spark-1.1",
    api: "openai-completions",
    base_url: "https://api.meta.ai/v1",
    context_window: 1_048_576,
    max_output_tokens: 131_072,
    supported_thinking_levels: ["minimal", "low", "medium", "high", "xhigh"],
    default_thinking_level: "medium",
    supports_managed_key: true,
    cost: { input: 1.25, output: 4.25, cached_input: 0.15, cache_write: 0 },
  };

  const model = buildModel(piFixture, "meta/muse-spark-1.1", null, config);

  expect(model).toMatchObject({
    id: "muse-spark-1.1",
    name: "muse-spark-1.1",
    provider: "meta",
    api: "openai-completions",
    baseUrl: "https://api.meta.ai/v1",
    reasoning: true,
    contextWindow: 1_048_576,
    maxTokens: 131_072,
    defaultThinkingLevel: "medium",
    supportedThinkingLevels: ["minimal", "low", "medium", "high", "xhigh"],
    cost: { input: 1.25, output: 4.25, cacheRead: 0.15, cacheWrite: 0 },
  });
});

test("fireworks models get session affinity and system-role compat defaults", () => {
  // Fireworks prompt caching is on by default but serverless cache hits ride
  // on the affinity headers pi-ai sends only when compat requests them, and
  // Fireworks chat templates can silently drop developer-role messages.
  const model = buildModel(piFixture, "fireworks/acme/custom-model");
  expect(model.compat).toEqual({
    sendSessionAffinityHeaders: true,
    supportsDeveloperRole: false,
  });

  const openai = buildModel(piFixture, "openai/acme-custom");
  expect(openai.compat).toBeUndefined();
});

test("registry compat keys win over the fireworks defaults", () => {
  const pi = {
    ...piFixture,
    getModel: () => ({
      id: "accounts/fireworks/models/kimi-k2p6",
      provider: "fireworks",
      api: "openai-completions",
      baseUrl: "https://api.fireworks.ai/inference/v1",
      compat: { supportsDeveloperRole: true, supportsCacheControlOnTools: false },
    }),
  };

  const model = buildModel(pi, "fireworks/moonshotai/Kimi-K2.6");
  expect(model.compat).toEqual({
    sendSessionAffinityHeaders: true,
    supportsDeveloperRole: true,
    supportsCacheControlOnTools: false,
  });
});

test("Fireworks Kimi K3 applies DeepSeek thinking format, image input, and low/high/max efforts", () => {
  // Kimi K3 is not in the installed Pi registry under the fireworks provider,
  // so the routing backend must supply the DeepSeek thinking format (to parse
  // the reasoning_content field Fireworks returns) and the image input
  // modality (Fireworks supports image input for K3). K3 always reasons and
  // accepts only low/high/max, so no level may map to a disabled wire value.
  const kimiConfig: ResolvedRouterModelConfig = {
    provider: "fireworks",
    native_model_id: "accounts/fireworks/models/kimi-k3",
    api: "openai-completions",
    base_url: "https://api.fireworks.ai/inference/v1",
    context_window: 1_048_576,
    max_output_tokens: 131_072,
    supported_thinking_levels: ["low", "high", "max"],
    default_thinking_level: "max",
    supports_managed_key: true,
    cost: { input: 3, output: 15, cached_input: 0.3, cache_write: 0 },
  };

  const model = buildModel(piFixture, "fireworks/moonshotai/Kimi-K3", null, kimiConfig);
  expect(model.compat).toMatchObject({
    sendSessionAffinityHeaders: true,
    supportsDeveloperRole: false,
    thinkingFormat: "deepseek",
    supportsReasoningEffort: true,
    requiresReasoningContentOnAssistantMessages: true,
  });
  expect(model.input).toEqual(["text", "image"]);
  expect(model.reasoning).toBe(true);
  expect(model.supportedThinkingLevels).toEqual(["low", "high", "max"]);
  expect(model.defaultThinkingLevel).toBe("max");
  // Unsupported levels must be nulled out, and "max" needs the explicit
  // provider-native spelling because Pi does not infer extended levels.
  expect(model.thinkingLevelMap).toMatchObject({
    off: null,
    minimal: null,
    medium: null,
    xhigh: null,
    max: "max",
  });
});

test("model metadata lookup uses Pi registry levels and local overrides", async () => {
  const metadata = await modelMetadataLookup({
    "openai/gpt-5.6-terra": {
      provider: "openai",
      native_model_id: "gpt-5.6-terra",
      api: "openai-responses",
      base_url: "https://api.openai.com/v1",
      context_window: 1_050_000,
      supported_thinking_levels: ["off", "low", "medium", "high", "xhigh", "max"],
      default_thinking_level: "medium",
      supports_managed_key: true,
      cost: { input: 2.5, output: 15, cached_input: 0.25, cache_write: 3.125 },
    },
    "anthropic/claude-fable-5": {
      provider: "anthropic",
      native_model_id: "claude-fable-5",
      api: "anthropic-messages",
      base_url: "https://api.anthropic.com",
      context_window: 1_000_000,
      supported_thinking_levels: ["low", "medium", "high", "xhigh", "max"],
      default_thinking_level: "high",
      supports_managed_key: true,
      cost: { input: 10, output: 50, cached_input: 1, cache_write: 12.5 },
    },
    "fireworks/deepseek-ai/DeepSeek-V4-Pro": {
      provider: "fireworks",
      native_model_id: "accounts/fireworks/models/deepseek-v4-pro",
      api: "openai-completions",
      base_url: "https://api.fireworks.ai/inference/v1",
      context_window: 1_000_000,
      supported_thinking_levels: ["off", "high", "max"],
      default_thinking_level: "high",
      supports_managed_key: true,
      cost: { input: 1.74, output: 3.48 },
    },
  });
  // Live Fireworks rejects reasoning_effort=minimal; the override drops it so
  // the router filters it before provider execution.
  expect(metadata("fireworks/deepseek-ai/DeepSeek-V4-Pro").supportedThinkingLevels).toEqual([
    "off",
    "high",
    "max",
  ]);
  expect(metadata("anthropic/claude-fable-5").supportedThinkingLevels).toEqual([
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
  ]);
  const terra = metadata("openai/gpt-5.6-terra");
  expect(terra.supportedThinkingLevels).toEqual([
    "off",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
  ]);
  expect(terra.model).toMatchObject({
    reasoning: true,
    defaultThinkingLevel: "medium",
    thinkingLevelMap: {
      minimal: null,
      xhigh: "xhigh",
      max: "max",
    },
  });
  const terraPiModel = terra.model as unknown as Parameters<
    typeof getPiSupportedThinkingLevels
  >[0];
  expect(getPiSupportedThinkingLevels(terraPiModel)).toEqual([
    "off",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
  ]);
  expect(clampThinkingLevel(terraPiModel, "max")).toBe("max");
});

test("Fireworks GLM pricing and config metadata are available to routing", async () => {
  const config: ResolvedRouterModelConfig = {
    provider: "fireworks",
    native_model_id: "accounts/fireworks/models/glm-5p2",
    api: "openai-completions",
    base_url: "https://api.fireworks.ai/inference/v1",
    context_window: 1_048_575,
    supported_thinking_levels: ["off", "high", "max"],
    default_thinking_level: "max",
    supports_managed_key: true,
    cost: { input: 1.4, output: 4.4, cached_input: 0.14, cache_write: 0 },
  };

  const model = buildModel(piFixture, "fireworks/zai-org/GLM-5.2", null, config);
  expect(model).toMatchObject({
    id: "accounts/fireworks/models/glm-5p2",
    provider: "fireworks",
    api: "openai-completions",
    baseUrl: "https://api.fireworks.ai/inference/v1",
    contextWindow: 1_048_575,
    defaultThinkingLevel: "max",
    cost: { input: 1.4, output: 4.4, cacheRead: 0.14, cacheWrite: 0 },
  });

  const metadata = await modelMetadataLookup({ "fireworks/zai-org/GLM-5.2": config });
  expect(metadata("fireworks/zai-org/GLM-5.2").model).toMatchObject({
    id: "accounts/fireworks/models/glm-5p2",
    provider: "fireworks",
    api: "openai-completions",
    baseUrl: "https://api.fireworks.ai/inference/v1",
    contextWindow: 1_048_575,
    defaultThinkingLevel: "max",
  });
  expect(metadata("fireworks/zai-org/GLM-5.2").supportedThinkingLevels).toEqual([
    "off",
    "high",
    "max",
  ]);
});

test("Fireworks DeepSeek pricing uses resolved catalog cache rates", async () => {
  const configs: Record<string, ResolvedRouterModelConfig> = {
    "fireworks/deepseek-ai/DeepSeek-V4-Pro": {
      provider: "fireworks",
      native_model_id: "accounts/fireworks/models/deepseek-v4-pro",
      api: "openai-completions",
      base_url: "https://api.fireworks.ai/inference/v1",
      context_window: 1_000_000,
      supports_managed_key: true,
      cost: { input: 1.74, output: 3.48, cached_input: 0.145, cache_write: 0 },
    },
    "fireworks/deepseek-ai/DeepSeek-V4-Flash": {
      provider: "fireworks",
      native_model_id: "accounts/fireworks/models/deepseek-v4-flash",
      api: "openai-completions",
      base_url: "https://api.fireworks.ai/inference/v1",
      context_window: 1_000_000,
      supports_managed_key: true,
      cost: { input: 0.14, output: 0.28, cached_input: 0.03, cache_write: 0 },
    },
  };

  const pro = buildModel(
    piFixture,
    "fireworks/deepseek-ai/DeepSeek-V4-Pro",
    null,
    configs["fireworks/deepseek-ai/DeepSeek-V4-Pro"]
  );
  const flash = buildModel(
    piFixture,
    "fireworks/deepseek-ai/DeepSeek-V4-Flash",
    null,
    configs["fireworks/deepseek-ai/DeepSeek-V4-Flash"]
  );

  expect(pro.cost).toEqual({ input: 1.74, output: 3.48, cacheRead: 0.145, cacheWrite: 0 });
  expect(flash.cost).toEqual({ input: 0.14, output: 0.28, cacheRead: 0.03, cacheWrite: 0 });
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
    chatCompletionsToInteraction(request),
    "sk-test",
    selectedModel,
    modelFixtures[selectedModel],
    piFixture
  );
}

function buildTestContext(request: ChatCompletionRequest): Record<string, unknown> {
  return buildContext(chatCompletionsToInteraction(request), OPENAI_TARGET);
}

function requestWithReasoning(reasoning: Partial<Pick<ChatCompletionRequest, "reasoning_effort">>): ChatCompletionRequest {
  return {
    model: "dari/routing",
    messages: [{ role: "user", content: "hello" }],
    ...reasoning,
  };
}

async function* providerEvents(
  events: Array<Record<string, unknown>>
): AsyncIterable<Record<string, unknown>> {
  yield* events;
}
