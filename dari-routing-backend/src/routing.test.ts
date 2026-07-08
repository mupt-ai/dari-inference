import { afterAll, afterEach, beforeEach, expect, mock, test } from "bun:test";

import type { ChatCompletionRequest } from "./types";

let selectorMessage: Record<string, unknown>;
let selectorMessageQueue: Array<Record<string, unknown>>;
let selectorRequests: Array<Record<string, unknown>>;
let selectorError: Error | null;
const originalFetch = globalThis.fetch;

mock.module("./pi", () => ({
  completeModel: async (args: { request: Record<string, unknown> }) => {
    selectorRequests.push(args.request);
    if (selectorError) throw selectorError;
    return selectorMessageQueue.shift() ?? selectorMessage;
  },
  streamModel: async () => {
    throw new Error("streamModel should not be called in routing tests");
  },
  modelContextWindow: async (modelId: string) => (modelId === "fireworks/deepseek-ai/DeepSeek-V4-Pro" ? 131000 : 128000),
  modelMetadataLookup: async () => (modelId: string) => ({
    model: { id: modelId, reasoning: false },
    supportedThinkingLevels: ["off", "minimal", "low", "medium", "high", "xhigh"],
  }),
}));

const { providerKeyForSelectedModel, resolveRouter, selectModel, validateRoutingRequest } = await import("./routing");
mock.restore();

beforeEach(() => {
  process.env.DARI_ROUTING_SELECTOR_API_KEY = "sk-selector";
  selectorRequests = [];
  selectorMessageQueue = [];
  selectorError = null;
  selectorMessage = {
    stopReason: "stop",
    content: [{ type: "text", text: JSON.stringify({ selected_model: "openai/gpt-4.1-mini", reason: "fast" }) }],
  };
});

afterEach(() => {
  delete process.env.DARI_ROUTING_SELECTOR_API_KEY;
  delete process.env.DARI_BACKEND_INTERNAL_URL;
  delete process.env.DARI_ROUTING_INTERNAL_TOKEN;
  globalThis.fetch = originalFetch;
});

afterAll(() => {
  mock.restore();
});

test("validates requests against saved router models", () => {
  expect(
    validateRoutingRequest(
      { model: "dari/routing", messages: [{ role: "user", content: "hello" }] },
      ["openai/gpt-4.1-mini", "openai/gpt-4.1-mini"],
    ),
  ).toEqual(["openai/gpt-4.1-mini"]);

  expect(() =>
    validateRoutingRequest(
      { model: "openai/gpt-4.1-mini", messages: [{ role: "user", content: "hello" }] },
      ["openai/gpt-4.1-mini"],
    ),
  ).toThrow("Only model 'dari/routing' is supported.");
  expect(() => validateRoutingRequest({ model: "dari/routing", messages: [] }, ["openai/gpt-4.1-mini"])).toThrow(
    "messages must include at least one message.",
  );
});

test("rejects unsupported message roles and remote image URLs", () => {
  expect(() =>
    validateRoutingRequest(
      { model: "dari/routing", messages: [{ role: "moderator", content: "hello" }] },
      ["openai/gpt-4.1-mini"],
    ),
  ).toThrow("Unsupported message role");

  expect(() =>
    validateRoutingRequest(
      {
        model: "dari/routing",
        messages: [
          { role: "user", content: [{ type: "image_url", image_url: { url: "https://example.com/image.png" } }] },
        ],
      },
      ["openai/gpt-4.1-mini"],
    ),
  ).toThrow("Unsupported image_url");
});

test("rejects malformed message content, options, tool history, and tool definitions", () => {
  expect(() =>
    validateRoutingRequest(
      { model: "dari/routing", messages: [{ role: "user", content: [null] } as any] },
      ["openai/gpt-4.1-mini"],
    ),
  ).toThrow("Unsupported content part");

  expect(() =>
    validateRoutingRequest(
      { model: "dari/routing", messages: [{ role: "user", content: { type: "text", text: "hello" } } as any] },
      ["openai/gpt-4.1-mini"],
    ),
  ).toThrow("content must be a string, an array, or null");

  expect(() =>
    validateRoutingRequest(
      { model: "dari/routing", messages: [{ role: "user", content: "hello" }], stream: "false" as any },
      ["openai/gpt-4.1-mini"],
    ),
  ).toThrow("stream must be a boolean");

  expect(() =>
    validateRoutingRequest(
      { model: "dari/routing", messages: [{ role: "user", content: "hello" }], n: 2 } as ChatCompletionRequest,
      ["openai/gpt-4.1-mini"],
    ),
  ).toThrow("Only n=1 is supported");

  expect(() =>
    validateRoutingRequest(
      { model: "dari/routing", messages: [{ role: "tool", content: "72 and sunny" }] },
      ["openai/gpt-4.1-mini"],
    ),
  ).toThrow("tool_call_id is required");

  expect(() =>
    validateRoutingRequest(
      {
        model: "dari/routing",
        messages: [{ role: "user", content: "hello" }],
        tools: [{ type: "function", function: { parameters: { type: "object" } } }],
      },
      ["openai/gpt-4.1-mini"],
    ),
  ).toThrow("function.name must be a non-empty string");
});

test("validates reasoning request options", () => {
  expect(() =>
    validateRoutingRequest(
      {
        model: "dari/routing",
        messages: [{ role: "user", content: "hello" }],
        reasoning_effort: "turbo" as never,
      },
      ["openai/gpt-4.1-mini"],
    ),
  ).toThrow("reasoning_effort is not supported.");

  expect(() =>
    validateRoutingRequest(
      {
        model: "dari/routing",
        messages: [{ role: "user", content: "hello" }],
        reasoning: "low" as never,
      },
      ["openai/gpt-4.1-mini"],
    ),
  ).toThrow("reasoning must be an object.");

  expect(() =>
    validateRoutingRequest(
      {
        model: "dari/routing",
        messages: [{ role: "user", content: "hello" }],
        reasoning_effort: "low",
        reasoning: { effort: "high" },
      },
      ["openai/gpt-4.1-mini"],
    ),
  ).toThrow("reasoning_effort and reasoning.effort must match");

  expect(
    validateRoutingRequest(
      {
        model: "dari/routing",
        messages: [{ role: "user", content: "hello" }],
        reasoning_effort: "off",
      },
      ["openai/gpt-4.1-mini"],
    ),
  ).toEqual(["openai/gpt-4.1-mini"]);
});

test("selects a model returned as strict JSON", async () => {
  const run = await selectModel({
    request: { model: "dari/routing", messages: [{ role: "user", content: "hello" }] },
    candidateModels: ["openai/gpt-4.1-mini"],
  });

  expect(run.decision).toEqual({ selectedModel: "openai/gpt-4.1-mini", reason: "fast" });
  expect(run.selectorModel).toBe("openai/gpt-5.4-nano");
  expect(run.outputText).toContain("openai/gpt-4.1-mini");
});

test("passes imported eval scorecards to the selector", async () => {
  await selectModel({
    request: { model: "dari/routing", messages: [{ role: "user", content: "debug this flaky test" }] },
    candidateModels: ["openai/gpt-4.1-mini", "anthropic/claude-sonnet-4-6"],
    evals: [
      {
        id: "evl_1",
        name: "SWE-bench Verified",
        description: "Resolved tasks.",
        min_score: 0,
        max_score: 100,
        source_kind: "user_upload",
        scores: [
          { model_id: "openai/gpt-4.1-mini", score: 67, notes: "fast" },
          { model_id: "anthropic/claude-sonnet-4-6", score: 81, notes: null },
          { model_id: "openai/not-enabled-legacy", score: 99, notes: "not enabled" },
        ],
      },
    ],
  });

  const selectorPayload = JSON.parse(
    String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content)
  );
  expect(selectorPayload.imported_evals).toEqual([
    {
      id: "evl_1",
      name: "SWE-bench Verified",
      description: "Resolved tasks.",
      min_score: 0,
      max_score: 100,
      source: "user_upload",
      scores: [
        { model_id: "openai/gpt-4.1-mini", score: 67, notes: "fast" },
        { model_id: "anthropic/claude-sonnet-4-6", score: 81, notes: null },
      ],
    },
  ]);
});

test("drops imported eval scorecards with no current candidate scores", async () => {
  await selectModel({
    request: { model: "dari/routing", messages: [{ role: "user", content: "debug this flaky test" }] },
    candidateModels: ["openai/gpt-4.1-mini"],
    evals: [
      {
        id: "evl_stale",
        name: "Old Stale Scorecard",
        description: null,
        min_score: 0,
        max_score: 100,
        source_kind: "dari_curated",
        scores: [{ model_id: "openai/not-enabled-legacy", score: 99, notes: "removed" }],
      },
    ],
  });

  const selectorPayload = JSON.parse(
    String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content)
  );
  expect(selectorPayload.imported_evals).toEqual([]);
});

test("passes public eval scorecards to the selector", async () => {
  await selectModel({
    request: { model: "dari/routing", messages: [{ role: "user", content: "debug this flaky test" }] },
    candidateModels: ["openai/gpt-4.1-mini", "anthropic/claude-sonnet-4-5"],
    evals: [
      {
        id: "evl_public_swe_bench_pro_public",
        name: "SWE-Bench Pro Public",
        description: "Public benchmark scores.",
        min_score: 0,
        max_score: 100,
        source_kind: "dari_curated",
        scores: [{ model_id: "anthropic/claude-sonnet-4-5", score: 43.6, notes: "Scale row" }],
      },
    ],
  });

  const selectorPayload = JSON.parse(
    String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content)
  );
  expect(selectorPayload.imported_evals[0]).toMatchObject({
    id: "evl_public_swe_bench_pro_public",
    source: "dari_curated",
    scores: [{ model_id: "anthropic/claude-sonnet-4-5", score: 43.6, notes: "Scale row" }],
  });
});

test("rejects invalid selector JSON instead of guessing", async () => {
  selectorMessage = { stopReason: "stop", content: [{ type: "text", text: "openai/gpt-4.1-mini" }] };

  await expect(
    selectModel({
      request: { model: "dari/routing", messages: [{ role: "user", content: "hello" }] },
      candidateModels: ["openai/gpt-4.1-mini"],
    }),
  ).rejects.toThrow("Selector returned invalid JSON.");
});

test("synthesizes a safe reason when selector omits one", async () => {
  selectorMessage = {
    stopReason: "stop",
    content: [{ type: "text", text: JSON.stringify({ selected_model: "openai/gpt-4.1-mini" }) }],
  };
  const run = await selectModel({
    request: { model: "dari/routing", messages: [{ role: "user", content: "hello" }] },
    candidateModels: ["openai/gpt-4.1-mini"],
  });

  expect(run.decision).toEqual({
    selectedModel: "openai/gpt-4.1-mini",
    reason: "Selector selected openai/gpt-4.1-mini; no reason was provided.",
  });
});

test("rejects thrown selector responses", async () => {
  selectorError = new Error("sk-selector leaked");
  await expect(
    selectModel({
      request: { model: "dari/routing", messages: [{ role: "user", content: "hello" }] },
      candidateModels: ["openai/gpt-4.1-mini"],
    }),
  ).rejects.toThrow("Selector request failed.");
});

test("rejects selector models outside the router", async () => {
  selectorMessage = {
    stopReason: "stop",
    content: [{ type: "text", text: JSON.stringify({ selected_model: "openai/o3", reason: "hard" }) }],
  };

  await expect(
    selectModel({
      request: { model: "dari/routing", messages: [{ role: "user", content: "hello" }] },
      candidateModels: ["openai/gpt-4.1-mini"],
    }),
  ).rejects.toThrow("Selector returned a model outside this router's enabled models.");
});

test("masks backend resolve errors before returning them to clients", async () => {
  process.env.DARI_BACKEND_INTERNAL_URL = "https://api.internal";
  process.env.DARI_ROUTING_INTERNAL_TOKEN = "internal-token";

  globalThis.fetch = (async () =>
    new Response(JSON.stringify({ detail: "Missing or invalid internal token." }), {
      status: 401,
      statusText: "Unauthorized",
      headers: { "Content-Type": "application/json" },
    })) as unknown as typeof fetch;

  await expect(resolveRouter({ routerId: "rtr_1", apiKey: "dak_1" })).rejects.toThrow(
    "Missing or invalid router/API key.",
  );

  globalThis.fetch = (async () =>
    new Response(JSON.stringify({ detail: "database fail" }), {
      status: 500,
      headers: { "Content-Type": "application/json" },
    })) as unknown as typeof fetch;

  await expect(resolveRouter({ routerId: "rtr_1", apiKey: "dak_1" })).rejects.toThrow("Router resolution failed.");

  globalThis.fetch = (async () => {
    throw new Error("network failure with secret detail");
  }) as unknown as typeof fetch;

  await expect(resolveRouter({ routerId: "rtr_1", apiKey: "dak_1" })).rejects.toThrow("Router resolution failed.");
});

test("requires a stored provider key for the selected model", () => {
  expect(
    providerKeyForSelectedModel({
      selectedModel: "fireworks/deepseek-ai/DeepSeek-V4-Pro",
      credentials: {
        organization_id: "org_1",
        enabled_models: ["fireworks/deepseek-ai/DeepSeek-V4-Pro"],
        provider_keys: { fireworks: " sk-fireworks " },
        provider_key_sources: { fireworks: "managed" },
      },
    }),
  ).toBe("sk-fireworks");

  expect(
    providerKeyForSelectedModel({
      selectedModel: "fireworks/zai-org/GLM-5.2",
      credentials: {
        organization_id: "org_1",
        enabled_models: ["fireworks/zai-org/GLM-5.2"],
        provider_keys: { fireworks: " sk-fireworks " },
        provider_key_sources: { fireworks: "managed" },
      },
    }),
  ).toBe("sk-fireworks");

  expect(() =>
    providerKeyForSelectedModel({
      selectedModel: "anthropic/claude-sonnet-4-6",
      credentials: {
        organization_id: "org_1",
        enabled_models: ["anthropic/claude-sonnet-4-6"],
        provider_keys: { openai: "sk-openai" },
      },
    }),
  ).toThrow("No stored Anthropic provider key is configured for this router.");

  expect(() =>
    providerKeyForSelectedModel({
      selectedModel: "openai/gpt-4.1-mini",
      credentials: {
        organization_id: "org_1",
        enabled_models: ["openai/gpt-4.1-mini"],
        provider_keys: {},
        provider_key_sources: { openai: "managed" },
      },
    }),
  ).toThrow("No Dari-managed OpenAI provider key is configured for this router.");
});

test("selector payload carries previous decision, cost estimates, and the cost directive", async () => {
  const run = await selectModel({
    request: { model: "dari/routing", messages: [{ role: "user", content: "hello" }] },
    candidateModels: ["openai/gpt-4.1-mini"],
    previousDecision: { model: "openai/gpt-4.1-mini", reason: "prior turn" },
    costEstimates: [
      {
        model: "openai/gpt-4.1-mini",
        cache_state: "warm",
        warm_tokens: 2000,
        est_prompt_tokens: 2500,
        est_input_cost_usd: 0.0012,
        output_cost_per_mtok: 14,
        pricing_known: true,
        fixed_turn_cost_estimate: {
          projected_turns: 10,
          output_tokens_per_turn: 2500,
          assumed_reasoning_effort: "medium",
          total_cost_usd: 0.014,
        },
      },
    ],
  });

  // The selector must stay pinned to a true off: inheriting the implicit
  // medium default would spend its SELECTOR_MAX_OUTPUT_TOKENS budget on
  // reasoning before the decision JSON is emitted.
  expect(selectorRequests[0].reasoning_effort).toBe("off");
  const systemText = String((selectorRequests[0].messages as Array<Record<string, unknown>>)[0].content);
  expect(systemText).toContain("capability is never traded away for cost");
  expect(systemText).toContain("Prefer previous_decision.model");
  expect(systemText).toContain("fixed_turn_cost_estimate.total_cost_usd");
  expect(systemText).toContain("preferred cost-comparison pool");
  expect(systemText).toContain("Do not discard those estimates just because some candidates lack them");
  expect(systemText).toContain("fallback cost evidence");

  const payload = JSON.parse(String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content));
  expect(payload.previous_decision).toEqual({ model: "openai/gpt-4.1-mini", reason: "prior turn" });
  expect(payload.cost_estimates[0]).toMatchObject({
    cache_state: "warm",
    output_cost_per_mtok: 14,
    fixed_turn_cost_estimate: { projected_turns: 10, total_cost_usd: 0.014 },
  });
  expect(run.decision.selectedModel).toBe("openai/gpt-4.1-mini");
});

test("selector sees image placeholders, never base64 bytes", async () => {
  const dataUrl = `data:image/png;base64,${"A".repeat(5000)}`;
  await selectModel({
    request: {
      model: "dari/routing",
      messages: [
        {
          role: "user",
          content: [
            { type: "text", text: "what is in this image?" },
            { type: "image_url", image_url: { url: dataUrl } },
          ],
        },
      ],
    },
    candidateModels: ["openai/gpt-4.1-mini"],
  });

  const serialized = String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content);
  expect(serialized).toContain("<image omitted>");
  expect(serialized).not.toContain("A".repeat(100));
  expect(serialized).toContain("what is in this image?");
});

test("context-length bounce trims oldest messages and retries", async () => {
  selectorMessageQueue = [
    {
      stopReason: "error",
      errorMessage: "This model's maximum context length is 400000 tokens. However, your messages resulted in 400500 tokens.",
    },
  ];
  const run = await selectModel({
    request: {
      model: "dari/routing",
      messages: [
        { role: "user", content: "x".repeat(4000) },
        { role: "assistant", content: "old reply" },
        { role: "user", content: "the question that matters" },
      ],
    },
    candidateModels: ["openai/gpt-4.1-mini"],
  });

  expect(run.decision.selectedModel).toBe("openai/gpt-4.1-mini");
  expect(selectorRequests).toHaveLength(2);
  const retried = JSON.parse(String((selectorRequests[1].messages as Array<Record<string, unknown>>)[1].content));
  const texts = retried.messages.map((message: Record<string, unknown>) => String(message.content));
  expect(texts[0]).toBe("<earlier messages truncated for routing>");
  expect(texts.some((text: string) => text.includes("the question that matters"))).toBe(true);
  expect(texts.some((text: string) => text.includes("x".repeat(4000)))).toBe(false);
});

test("non-context selector errors do not retry", async () => {
  selectorMessage = { stopReason: "error", errorMessage: "rate limited" };
  await expect(
    selectModel({
      request: { model: "dari/routing", messages: [{ role: "user", content: "hello" }] },
      candidateModels: ["openai/gpt-4.1-mini"],
    }),
  ).rejects.toThrow("Selector request failed.");
  expect(selectorRequests).toHaveLength(1);
});
