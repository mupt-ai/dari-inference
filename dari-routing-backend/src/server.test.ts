import { afterEach, beforeEach, expect, mock, test } from "bun:test";

const originalFetch = globalThis.fetch;
let providerCalls: Array<{ model: string; apiKey: string }>;

mock.module("./pi", () => ({
  completeModel: async (args: { model: string; apiKey: string }) => {
    providerCalls.push({ model: args.model, apiKey: args.apiKey });
    if (args.apiKey === "sk-selector") {
      return {
        stopReason: "stop",
        content: [{ type: "text", text: JSON.stringify({ selected_model: "openai/gpt-4.1-mini", reason: "fast" }) }],
      };
    }
    return {
      stopReason: "stop",
      timestamp: 1_700_000_000_000,
      usage: { input: 4, output: 2, totalTokens: 6 },
      content: [{ type: "text", text: "hello" }],
    };
  },
  streamModel: async () => {
    throw new Error("streamModel should not be called in this test");
  },
}));

const { handleRequest } = await import("./server");

beforeEach(() => {
  providerCalls = [];
  process.env.DARI_BACKEND_INTERNAL_URL = "https://api.internal";
  process.env.DARI_ROUTING_INTERNAL_TOKEN = "internal-token";
  process.env.DARI_ROUTING_SELECTOR_API_KEY = "sk-selector";
  delete process.env.DARI_ROUTING_SELECTOR_MODEL;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    expect(String(input)).toBe("https://api.internal/internal/routing/routers/rtr_managed/resolve");
    expect(init?.method).toBe("POST");
    expect(JSON.parse(String(init?.body))).toEqual({ api_key: "dak_router" });
    return Response.json({
      organization_id: "org_1",
      enabled_models: ["openai/gpt-4.1-mini"],
      provider_keys: { openai: "sk-managed-openai" },
      provider_key_sources: { openai: "managed" },
    });
  }) as unknown as typeof fetch;
});

afterEach(() => {
  delete process.env.DARI_BACKEND_INTERNAL_URL;
  delete process.env.DARI_ROUTING_INTERNAL_TOKEN;
  delete process.env.DARI_ROUTING_SELECTOR_API_KEY;
  delete process.env.DARI_ROUTING_SELECTOR_MODEL;
  globalThis.fetch = originalFetch;
});

test("chat completions use resolved managed provider keys for selected models", async () => {
  const response = await handleRequest(
    new Request("https://routing.test/rtr_managed/chat/completions", {
      method: "POST",
      headers: { Authorization: "Bearer dak_router", "Content-Type": "application/json" },
      body: JSON.stringify({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] }),
    }),
  );

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe("openai/gpt-4.1-mini");
  expect(response.headers.get("x-dari-provider-key-source")).toBe("managed");
  const body = await response.json();
  expect(body.dari_routing).toMatchObject({ selected_model: "openai/gpt-4.1-mini" });
  expect(body.choices[0].message.content).toBe("hello");
  expect(providerCalls).toHaveLength(2);
  expect(providerCalls[0].apiKey).toBe("sk-selector");
  expect(providerCalls[1]).toEqual({ model: "openai/gpt-4.1-mini", apiKey: "sk-managed-openai" });
});

test("agent-internal requests resolve routers by organization header", async () => {
  globalThis.fetch = (async (_input: RequestInfo | URL, init?: RequestInit) => {
    expect(JSON.parse(String(init?.body))).toEqual({ organization_id: "org_agent" });
    return Response.json({
      organization_id: "org_agent",
      enabled_models: ["openai/gpt-4.1-mini"],
      provider_keys: { openai: "sk-agent-openai" },
      provider_key_sources: { openai: "managed" },
    });
  }) as unknown as typeof fetch;

  const response = await handleRequest(
    new Request("https://routing.test/rtr_managed/chat/completions", {
      method: "POST",
      headers: {
        Authorization: "Bearer internal-token",
        "Content-Type": "application/json",
        "X-Dari-Organization-Id": "org_agent",
      },
      body: JSON.stringify({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] }),
    }),
  );

  expect(response.status).toBe(200);
  expect(providerCalls).toHaveLength(2);
  expect(providerCalls[0].apiKey).toBe("sk-selector");
  expect(providerCalls[1]).toEqual({ model: "openai/gpt-4.1-mini", apiKey: "sk-agent-openai" });
});
