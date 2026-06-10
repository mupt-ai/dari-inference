import { afterEach, beforeEach, expect, mock, test } from "bun:test";

const originalFetch = globalThis.fetch;
let providerCalls: Array<{ model: string; apiKey: string }>;
let selectorRequests: Array<Record<string, unknown>>;
let selectorDelayMs = 0;
let streamGapMsByModel: Record<string, number> = {};

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

mock.module("./pi", () => ({
  completeModel: async (args: { model: string; apiKey: string; request: Record<string, unknown> }) => {
    providerCalls.push({ model: args.model, apiKey: args.apiKey });
    if (args.apiKey === "sk-selector") {
      selectorRequests.push(args.request);
      if (selectorDelayMs > 0) await sleep(selectorDelayMs);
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
  streamModel: async (args: { model: string; apiKey: string }) => {
    providerCalls.push({ model: args.model, apiKey: args.apiKey });
    const gapMs = streamGapMsByModel[args.model] ?? 0;
    return {
      async *[Symbol.asyncIterator]() {
        yield { type: "text_delta", delta: "hel" };
        if (gapMs > 0) await sleep(gapMs);
        yield { type: "text_delta", delta: "lo" };
        yield {
          type: "done",
          message: { stopReason: "stop", usage: { input: 4, output: 2, totalTokens: 6 } },
        };
      },
    };
  },
}));

const { handleRequest, startServer } = await import("./server");

beforeEach(() => {
  providerCalls = [];
  selectorRequests = [];
  selectorDelayMs = 0;
  streamGapMsByModel = {};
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
      evals: [],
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

test("passes resolved eval scorecards to the selector", async () => {
  globalThis.fetch = (async (_input: RequestInfo | URL, init?: RequestInit) => {
    expect(JSON.parse(String(init?.body))).toEqual({ api_key: "dak_router" });
    return Response.json({
      organization_id: "org_1",
      enabled_models: ["openai/gpt-4.1-mini", "anthropic/claude-sonnet-4-6"],
      provider_keys: { openai: "sk-managed-openai", anthropic: "sk-anthropic" },
      provider_key_sources: { openai: "managed", anthropic: "user" },
      evals: [
        {
          id: "evl_swe",
          name: "SWE-bench Verified",
          description: "Resolved tasks.",
          min_score: 0,
          max_score: 100,
          source_kind: "user_upload",
          scores: [
            { model_id: "openai/gpt-4.1-mini", score: 67, notes: "fast" },
            { model_id: "anthropic/claude-sonnet-4-6", score: 81, notes: null },
          ],
        },
      ],
    });
  }) as unknown as typeof fetch;

  const response = await handleRequest(
    new Request("https://routing.test/rtr_managed/chat/completions", {
      method: "POST",
      headers: { Authorization: "Bearer dak_router", "Content-Type": "application/json" },
      body: JSON.stringify({ model: "dari/routing", messages: [{ role: "user", content: "debug this" }] }),
    }),
  );

  expect(response.status).toBe(200);
  const selectorPayload = JSON.parse(String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content));
  expect(selectorPayload.imported_evals).toEqual([
    {
      id: "evl_swe",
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

test("heuristic routers select deterministically without calling the selector", async () => {
  delete process.env.DARI_ROUTING_SELECTOR_API_KEY;
  globalThis.fetch = (async (_input: RequestInfo | URL, init?: RequestInit) => {
    expect(JSON.parse(String(init?.body))).toEqual({ api_key: "dak_router" });
    return Response.json({
      organization_id: "org_1",
      enabled_models: ["openai/gpt-5.5", "openai/gpt-4.1-mini"],
      provider_keys: { openai: "sk-managed-openai" },
      provider_key_sources: { openai: "managed" },
      routing_strategy: "heuristic",
      heuristic_config: {
        performance_weight: 0.2,
        price_weight: 0.8,
        eval_weights: { evl_swe: 1 },
      },
      model_prices: {
        "openai/gpt-5.5": { input: 5, output: 30 },
        "openai/gpt-4.1-mini": { input: 0.4, output: 1.6 },
      },
      evals: [
        {
          id: "evl_swe",
          name: "SWE-bench Verified",
          min_score: 0,
          max_score: 100,
          source_kind: "user_upload",
          scores: [
            { model_id: "openai/gpt-5.5", score: 80, notes: null },
            { model_id: "openai/gpt-4.1-mini", score: 60, notes: null },
          ],
        },
      ],
    });
  }) as unknown as typeof fetch;

  const response = await handleRequest(
    new Request("https://routing.test/rtr_managed/chat/completions", {
      method: "POST",
      headers: { Authorization: "Bearer dak_router", "Content-Type": "application/json" },
      body: JSON.stringify({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] }),
    }),
  );

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe("openai/gpt-4.1-mini");
  const body = await response.json();
  expect(body.dari_routing.selected_model).toBe("openai/gpt-4.1-mini");
  expect(body.dari_routing.reason).toContain("Heuristic routing");
  expect(providerCalls).toHaveLength(1);
  expect(providerCalls[0]).toEqual({ model: "openai/gpt-4.1-mini", apiKey: "sk-managed-openai" });
});

test("heuristic routers without a config fail explicitly", async () => {
  globalThis.fetch = (async () =>
    Response.json({
      organization_id: "org_1",
      enabled_models: ["openai/gpt-4.1-mini"],
      provider_keys: { openai: "sk-managed-openai" },
      provider_key_sources: { openai: "managed" },
      routing_strategy: "heuristic",
      evals: [],
    })) as unknown as typeof fetch;

  const response = await handleRequest(
    new Request("https://routing.test/rtr_managed/chat/completions", {
      method: "POST",
      headers: { Authorization: "Bearer dak_router", "Content-Type": "application/json" },
      body: JSON.stringify({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] }),
    }),
  );

  expect(response.status).toBe(502);
  const body = await response.json();
  expect(body.error.code).toBe("heuristic_config_missing");
  expect(providerCalls).toHaveLength(0);
});

test(
  "streaming survives slow SLM selector and silent stream gaps longer than Bun's default idle timeout",
  async () => {
    // Regression: Bun.serve defaults idleTimeout to 10s. The SLM selector
    // blocks before the first response byte, and routed models can stay
    // silent mid-stream; both previously got the socket killed mid-request.
    // Each window is exercised by its own request, run concurrently.
    selectorDelayMs = 13_000;
    streamGapMsByModel = { "openai/gpt-5.5": 13_000 };
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const routerId = String(input).match(/\/internal\/routing\/routers\/([^/]+)\/resolve/)?.[1];
      if (!routerId) return originalFetch(input, init);
      if (routerId === "rtr_slow_selector") {
        return Response.json({
          organization_id: "org_1",
          enabled_models: ["openai/gpt-4.1-mini"],
          provider_keys: { openai: "sk-managed-openai" },
          provider_key_sources: { openai: "managed" },
          evals: [],
        });
      }
      return Response.json({
        organization_id: "org_1",
        enabled_models: ["openai/gpt-5.5"],
        provider_keys: { openai: "sk-managed-openai" },
        provider_key_sources: { openai: "managed" },
        routing_strategy: "heuristic",
        heuristic_config: { performance_weight: 1, price_weight: 0, eval_weights: {} },
        evals: [],
      });
    }) as unknown as typeof fetch;

    const server = startServer(0);
    try {
      const streamChat = async (routerId: string) => {
        const response = await originalFetch(`http://localhost:${server.port}/${routerId}/chat/completions`, {
          method: "POST",
          headers: { Authorization: "Bearer dak_router", "Content-Type": "application/json" },
          body: JSON.stringify({ model: "dari/routing", stream: true, messages: [{ role: "user", content: "hello" }] }),
        });
        expect(response.status).toBe(200);
        return response.text();
      };

      const startedAt = Date.now();
      const [slowSelectorBody, streamGapBody] = await Promise.all([
        streamChat("rtr_slow_selector"),
        streamChat("rtr_stream_gap"),
      ]);
      const elapsedMs = Date.now() - startedAt;
      expect(elapsedMs).toBeGreaterThan(12_000);
      expect(elapsedMs).toBeLessThan(24_000);
      for (const body of [slowSelectorBody, streamGapBody]) {
        expect(body).toContain('"delta":{"content":"hel"}');
        expect(body).toContain('"delta":{"content":"lo"}');
        expect(body).toContain('"finish_reason":"stop"');
        expect(body).toContain("data: [DONE]");
      }
    } finally {
      server.stop(true);
    }
  },
  45_000,
);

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
