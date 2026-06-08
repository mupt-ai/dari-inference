import { afterEach, beforeEach, expect, mock, test } from "bun:test";

let selectorMessage: Record<string, unknown>;
let selectorRequests: Array<Record<string, unknown>>;
const originalFetch = globalThis.fetch;

mock.module("./pi", () => ({
  completeModel: async (args: { request: Record<string, unknown> }) => {
    selectorRequests.push(args.request);
    return selectorMessage;
  },
  streamModel: async () => {
    throw new Error("streamModel should not be called in routing tests");
  },
}));

const { providerKeyForSelectedModel, resolveRouter, selectModel, validateRoutingRequest } = await import("./routing");

beforeEach(() => {
  process.env.DARI_ROUTING_SELECTOR_API_KEY = "sk-selector";
  selectorRequests = [];
  selectorMessage = {
    stopReason: "stop",
    content: [{ type: "text", text: JSON.stringify({ selected_model: "openai/gpt-4.1-mini", reason: "fast" }) }],
  };
});

afterEach(() => {
  delete process.env.DARI_ROUTING_SELECTOR_API_KEY;
  delete process.env.DARI_ROUTING_SELECTOR_MODEL;
  delete process.env.DARI_BACKEND_INTERNAL_URL;
  delete process.env.DARI_ROUTING_INTERNAL_TOKEN;
  globalThis.fetch = originalFetch;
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

test("selects a model returned as strict JSON", async () => {
  const decision = await selectModel({
    request: { model: "dari/routing", messages: [{ role: "user", content: "hello" }] },
    candidateModels: ["openai/gpt-4.1-mini"],
  });

  expect(decision).toEqual({ selectedModel: "openai/gpt-4.1-mini", reason: "fast" });
});

test("passes imported eval scorecards to the selector", async () => {
  await selectModel({
    request: { model: "dari/routing", messages: [{ role: "user", content: "debug this flaky test" }] },
    candidateModels: ["openai/gpt-4.1-mini", "anthropic/claude-sonnet-4-5"],
    evals: [
      {
        id: "evl_1",
        name: "SWE-bench Verified",
        description: "Resolved tasks.",
        metric_name: "resolved",
        metric_unit: "percent",
        higher_is_better: true,
        source_kind: "user_upload",
        scores: [
          { model_id: "openai/gpt-4.1-mini", score: 67, notes: "fast" },
          { model_id: "anthropic/claude-sonnet-4-5", score: 81, notes: null },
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
      metric: "resolved",
      unit: "percent",
      higher_is_better: true,
      source: "user_upload",
      scores: [
        { model_id: "openai/gpt-4.1-mini", score: 67, notes: "fast" },
        { model_id: "anthropic/claude-sonnet-4-5", score: 81, notes: null },
      ],
    },
  ]);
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
});

test("requires a stored provider key for the selected model", () => {
  expect(
    providerKeyForSelectedModel({
      selectedModel: "openrouter/google/gemini-2.5-pro",
      credentials: {
        organization_id: "org_1",
        enabled_models: ["openrouter/google/gemini-2.5-pro"],
        provider_keys: { openrouter: "sk-openrouter" },
        provider_key_sources: { openrouter: "managed" },
      },
    }),
  ).toBe("sk-openrouter");

  expect(() =>
    providerKeyForSelectedModel({
      selectedModel: "anthropic/claude-sonnet-4-5",
      credentials: {
        organization_id: "org_1",
        enabled_models: ["anthropic/claude-sonnet-4-5"],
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
