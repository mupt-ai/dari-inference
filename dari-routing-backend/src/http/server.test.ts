import { createHmac } from "node:crypto";
import { afterAll, afterEach, beforeEach, expect, mock, test } from "bun:test";

const originalFetch = globalThis.fetch;
let providerCalls: Array<{
  model: string;
  apiKey: string;
  pricing?: Record<string, unknown> | null;
  sessionId?: string;
  defaultReasoningEffort?: string;
}>;
let selectorRequests: Array<Record<string, unknown>>;
let selectorResponse: Record<string, unknown>;
let selectorDelayMs = 0;
let selectorGate: Promise<void> | null;
let streamGapMsByModel: Record<string, number> = {};
let providerUsageOverride: Record<string, unknown> | null;
let providerThrowOnceByModel: Record<string, Error>;
let providerSoftErrorOnceByModel: Set<string>;
let usageCalls: Array<{ token: string | null; body: Record<string, unknown> }>;
let streamEvents: (() => AsyncIterable<Record<string, unknown>>) | null;
let modelMetadataById: Record<string, {
  model: Record<string, unknown>;
  supportedThinkingLevels: string[];
}>;

const DEFAULT_SELECTOR_MODEL = "openai/gpt-5.6-luna";

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

mock.module("../providers/pi", () => ({
  completeModel: async (args: {
    model: string;
    apiKey: string;
    pricing?: Record<string, unknown> | null;
    request: Record<string, unknown>;
    sessionId?: string;
    defaultReasoningEffort?: string;
  }) => {
    providerCalls.push({
      model: args.model,
      apiKey: args.apiKey,
      pricing: args.pricing,
      sessionId: args.sessionId,
      defaultReasoningEffort: args.defaultReasoningEffort,
    });
    if (args.apiKey === "sk-fail") {
      return {
        stopReason: "error",
        errorMessage: "401 invalid x-api-key sk-verysecretkey9876 provided",
        content: [],
      };
    }
    if (args.apiKey === "sk-selector") {
      selectorRequests.push(args.request);
      if (selectorGate) await selectorGate;
      if (selectorDelayMs > 0) await sleep(selectorDelayMs);
      return selectorResponse;
    }
    const providerError = providerThrowOnceByModel[args.model];
    if (providerError) {
      delete providerThrowOnceByModel[args.model];
      throw providerError;
    }
    if (providerSoftErrorOnceByModel.delete(args.model)) {
      return {
        stopReason: "error",
        errorMessage: "transient soft provider failure",
        content: [],
      };
    }
    return {
      stopReason: "stop",
      timestamp: 1_700_000_000_000,
      responseId: "resp_provider_1",
      usage:
        providerUsageOverride ?? {
          input: 4,
          output: 2,
          cacheRead: 1,
          totalTokens: 7,
          cost: { input: 0.0004, output: 0.0002, cacheRead: 0.0001, total: 0.0007 },
        },
      content: [{ type: "text", text: "hello" }],
    };
  },
  streamModel: async (args: {
    model: string;
    apiKey: string;
    pricing?: Record<string, unknown> | null;
    sessionId?: string;
    defaultReasoningEffort?: string;
  }) => {
    providerCalls.push({
      model: args.model,
      apiKey: args.apiKey,
      pricing: args.pricing,
      sessionId: args.sessionId,
      defaultReasoningEffort: args.defaultReasoningEffort,
    });
    const providerError = providerThrowOnceByModel[args.model];
    if (providerError) {
      delete providerThrowOnceByModel[args.model];
      throw providerError;
    }
    if (streamEvents) return streamEvents();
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
  modelContextWindow: async (modelId: string) => (modelId === "fireworks/deepseek-ai/DeepSeek-V4-Pro" ? 131000 : 128000),
  modelMetadataLookup: async () => (modelId: string) =>
    modelMetadataById[modelId] ?? {
      model: { id: modelId, reasoning: false },
      supportedThinkingLevels: ["off", "minimal", "low", "medium", "high", "xhigh"],
    },
}));

const { handleRequest, startServer } = await import("./server");
mock.restore();

let ingestPayloads: Array<Record<string, unknown>>;

function routerFetchMock(args: {
  resolveBodyCheck?: (body: Record<string, unknown>) => void;
  resolveResponse: Record<string, unknown>;
}): typeof fetch {
  return (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.endsWith("/internal/routing/requests")) {
      ingestPayloads.push(JSON.parse(String(init?.body)));
      return Response.json({ id: "rreq_test" }, { status: 202 });
    }
    if (url.endsWith("/internal/routing/usage")) {
      const headers = new Headers(init?.headers);
      usageCalls.push({ token: headers.get("x-dari-internal-token"), body: JSON.parse(String(init?.body)) });
      return Response.json({ event_id: "cost_1" });
    }
    expect(url).toBe("https://api.internal/internal/routing/routers/rtr_managed/resolve");
    expect(init?.method).toBe("POST");
    args.resolveBodyCheck?.(JSON.parse(String(init?.body)));
    return Response.json(args.resolveResponse);
  }) as unknown as typeof fetch;
}

// The router envelope every resolve response shares; tests spread this and
// override only the field under test.
const routerBase = {
  organization_id: "org_1",
  enabled_models: ["openai/gpt-4.1-mini"],
  provider_keys: { openai: "sk-managed-openai" },
  provider_key_sources: { openai: "managed" },
};

function postChat(body: Record<string, unknown>, headers?: Record<string, string>): Promise<Response> {
  return handleRequest(
    new Request("https://routing.test/rtr_managed/chat/completions", {
      method: "POST",
      headers: { Authorization: "Bearer dak_router", "Content-Type": "application/json", ...headers },
      body: JSON.stringify(body),
    }),
  );
}

function runtimeRoutingToken(args: {
  organizationId: string;
  routerId?: string;
  secret?: string;
  exp?: number;
}): string {
  const payload = Buffer.from(
    JSON.stringify({
      organization_id: args.organizationId,
      router_id: args.routerId ?? "rtr_managed",
      exp: args.exp ?? Math.floor(Date.now() / 1000) + 60,
    }),
  ).toString("base64url");
  const signature = createHmac("sha256", args.secret ?? "internal-token")
    .update(payload)
    .digest("base64url");
  return `dari_runtime_${payload}.${signature}`;
}

beforeEach(() => {
  providerCalls = [];
  selectorRequests = [];
  selectorResponse = {
    stopReason: "stop",
    content: [{ type: "text", text: JSON.stringify({ selected_model: "openai/gpt-4.1-mini", reason: "fast" }) }],
  };
  selectorDelayMs = 0;
  selectorGate = null;
  streamGapMsByModel = {};
  providerUsageOverride = null;
  providerThrowOnceByModel = {};
  providerSoftErrorOnceByModel = new Set();
  ingestPayloads = [];
  usageCalls = [];
  streamEvents = null;
  modelMetadataById = {
    "openai/gpt-4.1-mini": {
      model: {
        id: "gpt-4.1-mini",
        provider: "openai",
        api: "openai-responses",
        reasoning: false,
      },
      supportedThinkingLevels: ["off"],
    },
    "fireworks/deepseek-ai/DeepSeek-V4-Pro": {
      model: {
        id: "deepseek-ai/DeepSeek-V4-Pro",
        provider: "fireworks",
        api: "openai-completions",
        reasoning: true,
      },
      supportedThinkingLevels: ["off", "minimal", "low", "medium", "high"],
    },
  };
  process.env.DARI_BACKEND_INTERNAL_URL = "https://api.internal";
  process.env.DARI_ROUTING_INTERNAL_TOKEN = "internal-token";
  process.env.DARI_ROUTING_SELECTOR_API_KEY = "sk-selector";
  delete process.env.DARI_ROUTING_SELECTOR_MODEL;
  globalThis.fetch = routerFetchMock({
    resolveBodyCheck: (body) => {
      expect(body.api_key).toBe("dak_router");
      expect(Array.isArray(body.prefix_hashes)).toBe(true);
    },
    resolveResponse: {
      ...routerBase,
      evals: [],
    },
  });
});

afterEach(() => {
  delete process.env.DARI_BACKEND_INTERNAL_URL;
  delete process.env.DARI_ROUTING_INTERNAL_TOKEN;
  delete process.env.DARI_ROUTING_SELECTOR_API_KEY;
  delete process.env.DARI_ROUTING_SELECTOR_MODEL;
  globalThis.fetch = originalFetch;
});

afterAll(() => {
  mock.restore();
});

function chatRequest(body: Record<string, unknown>, headers: Record<string, string> = {}): Request {
  return new Request("https://routing.test/rtr_managed/chat/completions", {
    method: "POST",
    headers: { Authorization: "Bearer dak_router", "Content-Type": "application/json", ...headers },
    body: JSON.stringify(body),
  });
}

test("chat completions use resolved managed provider keys for selected models", async () => {
  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe("openai/gpt-4.1-mini");
  expect(response.headers.get("x-dari-provider-key-source")).toBe("managed");
  const body = await response.json();
  expect(body.dari_routing).toMatchObject({ selected_model: "openai/gpt-4.1-mini" });
  expect(body.choices[0].message.content).toBe("hello");
  expect(providerCalls).toHaveLength(2);
  expect(providerCalls[0].apiKey).toBe("sk-selector");
  expect(providerCalls[1]).toMatchObject({ model: "openai/gpt-4.1-mini", apiKey: "sk-managed-openai" });
});

test("chat completions continue when selector omits reason", async () => {
  selectorResponse = {
    stopReason: "stop",
    content: [{ type: "text", text: JSON.stringify({ selected_model: "openai/gpt-4.1-mini" }) }],
  };

  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });

  expect(response.status).toBe(200);
  const body = await response.json();
  expect(body.dari_routing).toMatchObject({
    selected_model: "openai/gpt-4.1-mini",
    reason: "Selector selected openai/gpt-4.1-mini; no reason was provided.",
  });
  expect(providerCalls).toHaveLength(2);
  expect(providerCalls[1]).toMatchObject({ model: "openai/gpt-4.1-mini", apiKey: "sk-managed-openai" });
});

test("custom routers start the previous model while the selector runs", async () => {
  selectorDelayMs = 25;
  const { optionsFingerprints, prefixChain } = await import("../context/fingerprint");
  const turn2 = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "next question" },
    ],
  };
  const chain = prefixChain("rtr_managed", turn2);
  const fps = optionsFingerprints(turn2);
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      routing_strategy: "custom",
      custom_config: {
        rules: [{ when: "all requests", use: "openai/gpt-4.1-mini" }],
      },
      speculative_routing: true,
      prefix_hits: [
        {
          hash: chain[1],
          conversation_id: "c-speculative-routing",
          model: "openai/gpt-4.1-mini",
          message_depth: 2,
          block_depth: 1,
          prompt_tokens: 2000,
          input_tokens: 0,
          cache_read_tokens: 1500,
          cache_write_tokens: 500,
          tool_choice_fp: fps.tool_choice_fp,
          response_format_fp: fps.response_format_fp,
          reason: "fast",
          updated_at: new Date().toISOString(),
        },
      ],
    },
  });

  const response = await postChat(turn2);
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(providerCalls).toHaveLength(2);
  expect(providerCalls[0]).toMatchObject({
    model: "openai/gpt-4.1-mini",
    apiKey: "sk-managed-openai",
    sessionId: "c-speculative-routing",
  });
  expect(providerCalls[1]).toMatchObject({
    model: DEFAULT_SELECTOR_MODEL,
    apiKey: "sk-selector",
    sessionId: "c-speculative-routing",
  });
  const selectorPayload = JSON.parse(
    String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content),
  );
  expect(selectorPayload.custom_rules).toEqual([
    { when: "all requests", use: "openai/gpt-4.1-mini" },
  ]);
  const body = await response.json();
  expect(body.dari_routing.selected_model).toBe("openai/gpt-4.1-mini");
  expect(ingestPayloads[0].selected_model).toBe("openai/gpt-4.1-mini");
  expect(usageCalls).toHaveLength(1);
  const startedAt = Date.parse(String(usageCalls[0].body.started_at));
  const endedAt = Date.parse(String(usageCalls[0].body.ended_at));
  expect(endedAt - startedAt).toBeGreaterThanOrEqual(20);
});

test("speculative-routing routers switch when the selector rejects the previous model", async () => {
  const { optionsFingerprints, prefixChain } = await import("../context/fingerprint");
  const turn2 = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "harder follow-up" },
    ],
  };
  const chain = prefixChain("rtr_managed", turn2);
  const fps = optionsFingerprints(turn2);
  selectorResponse = {
    stopReason: "stop",
    content: [
      {
        type: "text",
        text: JSON.stringify({
          selected_model: "anthropic/claude-sonnet-4-6",
          reason: "needs stronger reasoning",
        }),
      },
    ],
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: ["openai/gpt-4.1-mini", "anthropic/claude-sonnet-4-6"],
      provider_keys: {
        openai: "sk-managed-openai",
        anthropic: "sk-managed-anthropic",
      },
      provider_key_sources: {
        openai: "managed",
        anthropic: "managed",
      },
      speculative_routing: true,
      evals: [],
      prefix_hits: [
        {
          hash: chain[1],
          conversation_id: "c-low-switch",
          model: "openai/gpt-4.1-mini",
          message_depth: 2,
          block_depth: 1,
          prompt_tokens: 2000,
          input_tokens: 0,
          cache_read_tokens: 1500,
          cache_write_tokens: 500,
          tool_choice_fp: fps.tool_choice_fp,
          response_format_fp: fps.response_format_fp,
          reason: "fast",
          updated_at: new Date().toISOString(),
        },
      ],
    },
  });

  const response = await postChat(turn2);
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(providerCalls).toHaveLength(3);
  expect(providerCalls[0]).toMatchObject({ model: "openai/gpt-4.1-mini" });
  expect(providerCalls[1]).toMatchObject({ model: DEFAULT_SELECTOR_MODEL, apiKey: "sk-selector" });
  expect(providerCalls[2]).toMatchObject({
    model: "anthropic/claude-sonnet-4-6",
    apiKey: "sk-managed-anthropic",
    sessionId: "c-low-switch",
  });
  const body = await response.json();
  expect(body.dari_routing.selected_model).toBe("anthropic/claude-sonnet-4-6");
  expect(ingestPayloads[0].selected_model).toBe("anthropic/claude-sonnet-4-6");
  expect(usageCalls).toHaveLength(1);
  expect(usageCalls[0].body.model).toBe("anthropic/claude-sonnet-4-6");
});

test("custom speculative streaming finishes on the incumbent and applies a switch to the next stream", async () => {
  streamEvents = () =>
    (async function* () {
      yield { type: "text_delta", delta: "hel" };
      yield { type: "text_delta", delta: "lo" };
      yield {
        type: "done",
        message: {
          stopReason: "stop",
          usage: { input: 4, output: 2, totalTokens: 6 },
          content: [{ type: "text", text: "hello" }],
        },
      };
    })();
  let releaseSelector: () => void = () => {};
  selectorGate = new Promise<void>((resolve) => {
    releaseSelector = resolve;
  });
  selectorResponse = {
    stopReason: "stop",
    content: [
      {
        type: "text",
        text: JSON.stringify({
          selected_model: "anthropic/claude-sonnet-4-6",
          reason: "use the stronger model next turn",
        }),
      },
    ],
  };
  const { optionsFingerprints, prefixChain } = await import("../context/fingerprint");
  const turn2 = {
    model: "dari/routing",
    stream: true,
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "harder follow-up" },
    ],
  };
  const chain = prefixChain("rtr_managed", turn2);
  const fps = optionsFingerprints(turn2);
  const resolveResponse = {
    organization_id: "org_1",
    enabled_models: ["openai/gpt-4.1-mini", "anthropic/claude-sonnet-4-6"],
    provider_keys: {
      openai: "sk-managed-openai",
      anthropic: "sk-managed-anthropic",
    },
    provider_key_sources: {
      openai: "managed",
      anthropic: "managed",
    },
    routing_strategy: "custom",
    custom_config: {
      rules: [
        { when: "simple follow-ups", use: "openai/gpt-4.1-mini" },
        { when: "harder follow-ups", use: "anthropic/claude-sonnet-4-6" },
      ],
    },
    speculative_routing: true,
    evals: [],
    prefix_hits: [
      {
        hash: chain[1],
        conversation_id: "c-sticky-stream",
        model: "openai/gpt-4.1-mini",
        message_depth: 2,
        block_depth: 1,
        prompt_tokens: 2000,
        input_tokens: 0,
        cache_read_tokens: 1500,
        cache_write_tokens: 500,
        tool_choice_fp: fps.tool_choice_fp,
        response_format_fp: fps.response_format_fp,
        reason: "prior turn",
        updated_at: new Date().toISOString(),
      },
    ],
  };
  globalThis.fetch = routerFetchMock({ resolveResponse });

  const response = await postChat(turn2);
  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe("openai/gpt-4.1-mini");
  const reader = response.body!.getReader();
  const decoder = new TextDecoder();
  let body = "";
  while (!body.includes('"content":"hel"')) {
    const chunk = await reader.read();
    expect(chunk.done).toBe(false);
    body += decoder.decode(chunk.value, { stream: true });
  }
  expect(providerCalls[0]).toMatchObject({ model: "openai/gpt-4.1-mini", apiKey: "sk-managed-openai" });
  expect(providerCalls[1]).toMatchObject({ model: DEFAULT_SELECTOR_MODEL, apiKey: "sk-selector" });
  let streamCompleted = false;
  const completedBody = (async () => {
    while (true) {
      const chunk = await reader.read();
      if (chunk.done) break;
      body += decoder.decode(chunk.value, { stream: true });
    }
    body += decoder.decode();
    streamCompleted = true;
    return body;
  })();
  await Bun.sleep(0);
  await Bun.sleep(0);
  // Incumbent tokens arrive immediately, but terminal completion waits until
  // the selector result has been persisted for an immediate follow-up.
  expect(streamCompleted).toBe(false);
  expect(ingestPayloads).toHaveLength(0);

  releaseSelector();
  body = await completedBody;
  expect(body).toContain('"selected_model":"openai/gpt-4.1-mini"');
  expect(ingestPayloads).toHaveLength(1);
  const ingest = ingestPayloads[0];
  expect(ingest.selected_model).toBe("openai/gpt-4.1-mini");
  expect(ingest.decision_details).toMatchObject({
    speculative_stream: {
      serving_model: "openai/gpt-4.1-mini",
      next_model: "anthropic/claude-sonnet-4-6",
    },
  });
  expect(ingest.decision_details).toHaveProperty("custom_rules");
  expect(ingest.prefix_entry).toMatchObject({
    model: "openai/gpt-4.1-mini",
    next_model: "anthropic/claude-sonnet-4-6",
  });

  const prefixEntry = ingest.prefix_entry as Record<string, unknown>;
  providerCalls = [];
  ingestPayloads = [];
  selectorRequests = [];
  selectorGate = null;
  const turn3 = {
    model: "dari/routing",
    stream: true,
    messages: [
      ...turn2.messages,
      { role: "assistant", content: "hello" },
      { role: "user", content: "one more follow-up" },
    ],
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...resolveResponse,
      prefix_hits: [
        {
          ...prefixEntry,
          hash: prefixEntry.prefix_hash,
          updated_at: new Date().toISOString(),
        },
      ],
    },
  });

  const nextResponse = await postChat(turn3);
  expect(nextResponse.status).toBe(200);
  expect(nextResponse.headers.get("x-dari-selected-model")).toBe("anthropic/claude-sonnet-4-6");
  const nextBody = await nextResponse.text();
  expect(nextBody).toContain('"selected_model":"anthropic/claude-sonnet-4-6"');
  expect(providerCalls[0]).toMatchObject({
    model: "anthropic/claude-sonnet-4-6",
    apiKey: "sk-managed-anthropic",
  });
  expect(providerCalls[1]).toMatchObject({ model: DEFAULT_SELECTOR_MODEL, apiKey: "sk-selector" });
});

test("custom speculative streaming does not serve a previous model removed from its rules", async () => {
  const { optionsFingerprints, prefixChain } = await import("../context/fingerprint");
  const payload = {
    model: "dari/routing",
    stream: true,
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "follow-up after a rule edit" },
    ],
  };
  const chain = prefixChain("rtr_managed", payload);
  const fps = optionsFingerprints(payload);
  selectorResponse = {
    stopReason: "stop",
    content: [
      {
        type: "text",
        text: JSON.stringify({
          selected_model: "anthropic/claude-sonnet-4-6",
          reason: "the only model allowed by the current rules",
        }),
      },
    ],
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: ["openai/gpt-4.1-mini", "anthropic/claude-sonnet-4-6"],
      provider_keys: {
        openai: "sk-managed-openai",
        anthropic: "sk-managed-anthropic",
      },
      provider_key_sources: {
        openai: "managed",
        anthropic: "managed",
      },
      routing_strategy: "custom",
      custom_config: {
        rules: [{ when: "all requests", use: "anthropic/claude-sonnet-4-6" }],
      },
      speculative_routing: true,
      evals: [],
      prefix_hits: [
        {
          hash: chain[1],
          conversation_id: "c-custom-rule-edit",
          model: "openai/gpt-4.1-mini",
          message_depth: 2,
          block_depth: 1,
          prompt_tokens: 100,
          input_tokens: 100,
          cache_read_tokens: 0,
          cache_write_tokens: 0,
          tool_choice_fp: fps.tool_choice_fp,
          response_format_fp: fps.response_format_fp,
          reason: "allowed by the old rules",
          updated_at: new Date().toISOString(),
        },
      ],
    },
  });

  const response = await postChat(payload);
  expect(response.status).toBe(200);
  await response.text();

  expect(response.headers.get("x-dari-selected-model")).toBe(
    "anthropic/claude-sonnet-4-6",
  );
  expect(providerCalls).toHaveLength(2);
  expect(providerCalls[0]).toMatchObject({
    model: DEFAULT_SELECTOR_MODEL,
    apiKey: "sk-selector",
  });
  expect(providerCalls[1]).toMatchObject({
    model: "anthropic/claude-sonnet-4-6",
    apiKey: "sk-managed-anthropic",
  });
});

test("speculative stream setup fallback does not attribute selector failures to the incumbent", async () => {
  const { optionsFingerprints, prefixChain } = await import("../context/fingerprint");
  const payload = {
    model: "dari/routing",
    stream: true,
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "follow-up" },
    ],
  };
  const chain = prefixChain("rtr_managed", payload);
  const fps = optionsFingerprints(payload);
  providerThrowOnceByModel["openai/gpt-4.1-mini"] = new Error(
    "incumbent stream setup failed",
  );
  process.env.DARI_ROUTING_SELECTOR_API_KEY = "";
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      speculative_routing: true,
      evals: [],
      prefix_hits: [
        {
          hash: chain[1],
          conversation_id: "c-stream-setup-fallback",
          model: "openai/gpt-4.1-mini",
          message_depth: 2,
          block_depth: 1,
          prompt_tokens: 100,
          input_tokens: 100,
          cache_read_tokens: 0,
          cache_write_tokens: 0,
          tool_choice_fp: fps.tool_choice_fp,
          response_format_fp: fps.response_format_fp,
          reason: "prior turn",
          updated_at: new Date().toISOString(),
        },
      ],
    },
  });

  const response = await postChat(payload);
  await Bun.sleep(0);

  expect(response.status).toBe(500);
  expect(providerCalls).toHaveLength(1);
  expect(ingestPayloads).toHaveLength(1);
  expect(ingestPayloads[0]).toMatchObject({
    status: "selector_error",
    selected_model: null,
    provider_call: null,
  });
});

test("speculative streaming falls back to the serving model when next_model is unavailable", async () => {
  const { optionsFingerprints, prefixChain } = await import("../context/fingerprint");
  const payload = {
    model: "dari/routing",
    stream: true,
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "follow-up" },
    ],
  };
  const chain = prefixChain("rtr_managed", payload);
  const fps = optionsFingerprints(payload);
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: ["openai/gpt-4.1-mini", "anthropic/claude-sonnet-4-6"],
      provider_keys: {
        openai: "sk-managed-openai",
        anthropic: "sk-managed-anthropic",
      },
      provider_key_sources: {
        openai: "managed",
        anthropic: "managed",
      },
      speculative_routing: true,
      evals: [],
      prefix_hits: [
        {
          hash: chain[1],
          conversation_id: "c-stale-next-model",
          model: "openai/gpt-4.1-mini",
          next_model: "google/gemini-disabled",
          message_depth: 2,
          block_depth: 1,
          prompt_tokens: 100,
          input_tokens: 100,
          cache_read_tokens: 0,
          cache_write_tokens: 0,
          tool_choice_fp: fps.tool_choice_fp,
          response_format_fp: fps.response_format_fp,
          reason: "use the now-disabled model",
          updated_at: new Date().toISOString(),
        },
      ],
    },
  });

  const response = await postChat(payload);
  expect(response.status).toBe(200);
  await response.text();
  expect(providerCalls[0]).toMatchObject({
    model: "openai/gpt-4.1-mini",
    apiKey: "sk-managed-openai",
  });
  expect(response.headers.get("x-dari-selected-model")).toBe("openai/gpt-4.1-mini");
});

test("speculative-routing false keeps the selector-first provider order", async () => {
  const { optionsFingerprints, prefixChain } = await import("../context/fingerprint");
  const turn2 = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "next question" },
    ],
  };
  const chain = prefixChain("rtr_managed", turn2);
  const fps = optionsFingerprints(turn2);
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      speculative_routing: false,
      prefix_hits: [
        {
          hash: chain[1],
          conversation_id: "c-low-disabled",
          model: "openai/gpt-4.1-mini",
          message_depth: 2,
          block_depth: 1,
          prompt_tokens: 2000,
          input_tokens: 0,
          cache_read_tokens: 1500,
          cache_write_tokens: 500,
          tool_choice_fp: fps.tool_choice_fp,
          response_format_fp: fps.response_format_fp,
          reason: "fast",
          updated_at: new Date().toISOString(),
        },
      ],
    },
  });

  const response = await postChat(turn2);

  expect(response.status).toBe(200);
  expect(providerCalls).toHaveLength(2);
  expect(providerCalls[0]).toMatchObject({ model: DEFAULT_SELECTOR_MODEL, apiKey: "sk-selector" });
  expect(providerCalls[1]).toMatchObject({
    model: "openai/gpt-4.1-mini",
    apiKey: "sk-managed-openai",
    sessionId: "c-low-disabled",
  });
});

test("speculative-routing falls back when the speculative provider rejects", async () => {
  const { optionsFingerprints, prefixChain } = await import("../context/fingerprint");
  const turn2 = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "next question" },
    ],
  };
  const chain = prefixChain("rtr_managed", turn2);
  const fps = optionsFingerprints(turn2);
  providerThrowOnceByModel["openai/gpt-4.1-mini"] = new Error("transient provider failure");
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      speculative_routing: true,
      prefix_hits: [
        {
          hash: chain[1],
          conversation_id: "c-low-retry",
          model: "openai/gpt-4.1-mini",
          message_depth: 2,
          block_depth: 1,
          prompt_tokens: 2000,
          input_tokens: 0,
          cache_read_tokens: 1500,
          cache_write_tokens: 500,
          tool_choice_fp: fps.tool_choice_fp,
          response_format_fp: fps.response_format_fp,
          reason: "fast",
          updated_at: new Date().toISOString(),
        },
      ],
    },
  });

  const response = await postChat(turn2);
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(providerCalls).toHaveLength(3);
  expect(providerCalls[0]).toMatchObject({ model: "openai/gpt-4.1-mini" });
  expect(providerCalls[1]).toMatchObject({ model: DEFAULT_SELECTOR_MODEL, apiKey: "sk-selector" });
  expect(providerCalls[2]).toMatchObject({
    model: "openai/gpt-4.1-mini",
    apiKey: "sk-managed-openai",
    sessionId: "c-low-retry",
  });
  expect(ingestPayloads[0].selected_model).toBe("openai/gpt-4.1-mini");
});

test("speculative-routing retries when the speculative provider returns a soft error", async () => {
  const { optionsFingerprints, prefixChain } = await import("../context/fingerprint");
  const turn2 = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "next question" },
    ],
  };
  const chain = prefixChain("rtr_managed", turn2);
  const fps = optionsFingerprints(turn2);
  providerSoftErrorOnceByModel.add("openai/gpt-4.1-mini");
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      speculative_routing: true,
      prefix_hits: [
        {
          hash: chain[1],
          conversation_id: "c-low-soft-retry",
          model: "openai/gpt-4.1-mini",
          message_depth: 2,
          block_depth: 1,
          prompt_tokens: 2000,
          input_tokens: 0,
          cache_read_tokens: 1500,
          cache_write_tokens: 500,
          tool_choice_fp: fps.tool_choice_fp,
          response_format_fp: fps.response_format_fp,
          reason: "fast",
          updated_at: new Date().toISOString(),
        },
      ],
    },
  });

  const response = await postChat(turn2);
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(providerCalls).toHaveLength(3);
  expect(providerCalls[0]).toMatchObject({ model: "openai/gpt-4.1-mini" });
  expect(providerCalls[1]).toMatchObject({ model: DEFAULT_SELECTOR_MODEL, apiKey: "sk-selector" });
  expect(providerCalls[2]).toMatchObject({
    model: "openai/gpt-4.1-mini",
    apiKey: "sk-managed-openai",
    sessionId: "c-low-soft-retry",
  });
  expect(ingestPayloads[0]).toMatchObject({
    status: "completed",
    selected_model: "openai/gpt-4.1-mini",
  });
});

test("speculative-routing skips speculation when credits are exhausted", async () => {
  const { optionsFingerprints, prefixChain } = await import("../context/fingerprint");
  const turn2 = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "next question" },
    ],
  };
  const chain = prefixChain("rtr_managed", turn2);
  const fps = optionsFingerprints(turn2);
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      enabled_models: ["openai/gpt-4.1-mini", "anthropic/claude-sonnet-4-6"],
      provider_keys: { openai: "sk-user-openai", anthropic: "sk-managed-anthropic" },
      provider_key_sources: { openai: "user", anthropic: "managed" },
      credit_exhausted: true,
      speculative_routing: true,
      evals: [],
      prefix_hits: [
        {
          hash: chain[1],
          conversation_id: "c-low-exhausted",
          model: "openai/gpt-4.1-mini",
          message_depth: 2,
          block_depth: 1,
          prompt_tokens: 2000,
          input_tokens: 0,
          cache_read_tokens: 1500,
          cache_write_tokens: 500,
          tool_choice_fp: fps.tool_choice_fp,
          response_format_fp: fps.response_format_fp,
          reason: "fast",
          updated_at: new Date().toISOString(),
        },
      ],
    },
  });

  const response = await postChat(turn2);

  expect(response.status).toBe(200);
  expect(providerCalls).toHaveLength(2);
  expect(providerCalls[0]).toMatchObject({ model: DEFAULT_SELECTOR_MODEL, apiKey: "sk-selector" });
  expect(providerCalls[1]).toMatchObject({
    model: "openai/gpt-4.1-mini",
    apiKey: "sk-user-openai",
    sessionId: "c-low-exhausted",
  });
  expect(usageCalls).toHaveLength(0);
});

test("passes resolved eval scorecards to the selector", async () => {
  globalThis.fetch = routerFetchMock({
    resolveBodyCheck: (body) => expect(body.api_key).toBe("dak_router"),
    resolveResponse: {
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
    },
  });

  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "debug this" }] });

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

test("filters reasoning-incompatible candidates before selector routing", async () => {
  selectorResponse = {
    stopReason: "stop",
    content: [
      {
        type: "text",
        text: JSON.stringify({
          selected_model: "fireworks/deepseek-ai/DeepSeek-V4-Pro",
          reason: "supports requested reasoning",
        }),
      },
    ],
  };
  globalThis.fetch = routerFetchMock({
    resolveBodyCheck: (body) => expect(body.api_key).toBe("dak_router"),
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: ["openai/gpt-4.1-mini", "fireworks/deepseek-ai/DeepSeek-V4-Pro"],
      provider_keys: {
        openai: "sk-managed-openai",
        fireworks: "sk-fireworks",
      },
      provider_key_sources: {
        openai: "managed",
        fireworks: "user",
      },
      evals: [],
    },
  });

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "use deep reasoning" }],
    reasoning_effort: "high",
  });

  expect(response.status).toBe(200);
  const selectorPayload = JSON.parse(String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content));
  expect(selectorPayload.candidate_models).toEqual(["fireworks/deepseek-ai/DeepSeek-V4-Pro"]);
  expect(providerCalls[1]).toMatchObject({
    model: "fireworks/deepseek-ai/DeepSeek-V4-Pro",
    apiKey: "sk-fireworks",
  });
});

test("drops previous decision when reasoning filter removes its model", async () => {
  const { optionsFingerprints, prefixChain } = await import("../context/fingerprint");
  const turn2 = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "use deep reasoning" },
    ],
    reasoning_effort: "high" as const,
  };
  const chain = prefixChain("rtr_managed", turn2);
  const fps = optionsFingerprints(turn2);
  selectorResponse = {
    stopReason: "stop",
    content: [
      {
        type: "text",
        text: JSON.stringify({
          selected_model: "fireworks/deepseek-ai/DeepSeek-V4-Pro",
          reason: "supports requested reasoning",
        }),
      },
    ],
  };
  globalThis.fetch = routerFetchMock({
    resolveBodyCheck: (body) => expect(body.api_key).toBe("dak_router"),
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: ["openai/gpt-4.1-mini", "fireworks/deepseek-ai/DeepSeek-V4-Pro"],
      provider_keys: {
        openai: "sk-managed-openai",
        fireworks: "sk-fireworks",
      },
      provider_key_sources: {
        openai: "managed",
        fireworks: "user",
      },
      prefix_hits: [
        {
          hash: chain[1],
          conversation_id: "c-openai",
          model: "openai/gpt-4.1-mini",
          message_depth: 2,
          block_depth: 2,
          prompt_tokens: 2000,
          input_tokens: 0,
          cache_read_tokens: 1500,
          cache_write_tokens: 500,
          tool_choice_fp: fps.tool_choice_fp,
          response_format_fp: fps.response_format_fp,
          reason: "prior OpenAI turn",
          updated_at: new Date().toISOString(),
        },
      ],
      evals: [],
    },
  });

  const response = await postChat(turn2);

  expect(response.status).toBe(200);
  const selectorPayload = JSON.parse(String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content));
  expect(selectorPayload.candidate_models).toEqual(["fireworks/deepseek-ai/DeepSeek-V4-Pro"]);
  expect(selectorPayload.previous_decision).toBeNull();
  expect(providerCalls[1]).toMatchObject({
    model: "fireworks/deepseek-ai/DeepSeek-V4-Pro",
    apiKey: "sk-fireworks",
    sessionId: "c-openai",
  });
});

test("rejects before selector when no enabled model supports requested reasoning", async () => {
  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "hello" }],
    reasoning_effort: "low",
  });

  expect(response.status).toBe(400);
  expect(providerCalls).toHaveLength(0);
  expect(selectorRequests).toHaveLength(0);
  const body = await response.json();
  expect(body.error).toMatchObject({
    code: "unsupported_reasoning_effort",
    param: "reasoning_effort",
  });
});

test("heuristic routers select deterministically without calling the selector", async () => {
  delete process.env.DARI_ROUTING_SELECTOR_API_KEY;
  globalThis.fetch = routerFetchMock({
    resolveBodyCheck: (body) => expect(body.api_key).toBe("dak_router"),
    resolveResponse: {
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
    },
  });

  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe("openai/gpt-4.1-mini");
  const body = await response.json();
  expect(body.dari_routing.selected_model).toBe("openai/gpt-4.1-mini");
  expect(body.dari_routing.reason).toContain("Heuristic routing");
  expect(providerCalls).toHaveLength(1);
  expect(providerCalls[0]).toMatchObject({ model: "openai/gpt-4.1-mini", apiKey: "sk-managed-openai" });
  // The conversation id still rides along as pi-ai sessionId.
  expect(providerCalls[0].sessionId).toBe(body.dari_routing.conversation_id);

  // Heuristic requests are logged like SLM ones: completed status, the
  // strategy in decision_details, no selector run, and a prefix entry.
  expect(ingestPayloads).toHaveLength(1);
  const ingest = ingestPayloads[0];
  expect(ingest.status).toBe("completed");
  expect(ingest.selected_model).toBe("openai/gpt-4.1-mini");
  expect(ingest.decision_details).toEqual({ strategy: "heuristic" });
  expect(ingest.selector).toBeNull();
  expect(ingest.prefix_entry).not.toBeNull();
});

test("heuristic price scoring uses cache-aware catalog estimates", async () => {
  delete process.env.DARI_ROUTING_SELECTOR_API_KEY;
  const { optionsFingerprints, prefixChain } = await import("../context/fingerprint");
  const warmModel = "openai/high-input-cache-discount";
  const coldModel = "openai/low-input-no-cache";
  const turn2 = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "next question" },
    ],
  };
  const chain = prefixChain("rtr_managed", turn2);
  const fps = optionsFingerprints(turn2);
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: [warmModel, coldModel],
      provider_keys: { openai: "sk-managed-openai" },
      provider_key_sources: { openai: "managed" },
      routing_strategy: "heuristic",
      heuristic_config: { performance_weight: 0, price_weight: 1, eval_weights: {} },
      model_prices: {
        [warmModel]: { input: 10, output: 1, cached_input: 0.1, cache_write: 0 },
        [coldModel]: { input: 1, output: 1 },
      },
      prefix_hits: [
        {
          hash: chain[1],
          conversation_id: "c-cache-aware-heuristic",
          model: warmModel,
          message_depth: 2,
          block_depth: 2,
          prompt_tokens: 2000,
          input_tokens: 0,
          cache_read_tokens: 2000,
          cache_write_tokens: 0,
          tool_choice_fp: fps.tool_choice_fp,
          response_format_fp: fps.response_format_fp,
          reason: "prior warm model turn",
          updated_at: new Date().toISOString(),
        },
      ],
      evals: [],
    },
  });

  const response = await postChat(turn2);
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe(warmModel);
  expect(providerCalls).toHaveLength(1);
  expect(providerCalls[0]).toMatchObject({
    model: warmModel,
    pricing: { input: 10, output: 1, cacheRead: 0.1, cacheWrite: 0 },
  });
});

test("catalog prices without cached rates bill cache buckets at input rate", async () => {
  const { optionsFingerprints, prefixChain } = await import("../context/fingerprint");
  const model = "fireworks/acme/custom-model";
  const turn2 = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "next question" },
    ],
  };
  const chain = prefixChain("rtr_managed", turn2);
  const fps = optionsFingerprints(turn2);
  selectorResponse = {
    stopReason: "stop",
    content: [{ type: "text", text: JSON.stringify({ selected_model: model, reason: "catalog model" }) }],
  };
  globalThis.fetch = routerFetchMock({
    resolveBodyCheck: (body) => expect(body.api_key).toBe("dak_router"),
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: [model],
      provider_keys: { fireworks: "sk-fireworks" },
      provider_key_sources: { fireworks: "managed" },
      model_prices: { [model]: { input: 2, output: 8 } },
      prefix_hits: [
        {
          hash: chain[1],
          conversation_id: "c-catalog",
          model,
          message_depth: 2,
          block_depth: 2,
          prompt_tokens: 2000,
          input_tokens: 0,
          cache_read_tokens: 2000,
          cache_write_tokens: 0,
          tool_choice_fp: fps.tool_choice_fp,
          response_format_fp: fps.response_format_fp,
          reason: "prior catalog turn",
          updated_at: new Date().toISOString(),
        },
      ],
      evals: [],
    },
  });

  const response = await postChat(turn2);

  expect(response.status).toBe(200);
  expect(providerCalls[1]).toMatchObject({
    model,
    apiKey: "sk-fireworks",
    // No published cached rate: cached buckets bill at the input rate,
    // never for free.
    pricing: { input: 2, output: 8, cacheRead: 2, cacheWrite: 2 },
  });
  const selectorPayload = JSON.parse(String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content));
  const estimate = selectorPayload.cost_estimates[0] as Record<string, number>;
  expect(estimate.warm_tokens).toBe(2000);
  expect(estimate.est_input_cost_usd).toBeCloseTo(
    (estimate.est_prompt_tokens * 2) / 1_000_000,
    12
  );
});

test("catalog cached rates flow into estimates and provider pricing alike", async () => {
  const { optionsFingerprints, prefixChain } = await import("../context/fingerprint");
  const model = "fireworks/deepseek-ai/DeepSeek-V4-Flash";
  const turn2 = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "next question" },
    ],
  };
  const chain = prefixChain("rtr_managed", turn2);
  const fps = optionsFingerprints(turn2);
  selectorResponse = {
    stopReason: "stop",
    content: [{ type: "text", text: JSON.stringify({ selected_model: model, reason: "warm fireworks" }) }],
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: [model],
      provider_keys: { fireworks: "sk-fireworks" },
      provider_key_sources: { fireworks: "managed" },
      model_prices: { [model]: { input: 0.14, output: 0.28, cached_input: 0.03, cache_write: 0 } },
      model_configs: {
        [model]: {
          provider: "fireworks",
          native_model_id: "accounts/fireworks/models/deepseek-v4-flash",
          api: "openai-completions",
          base_url: "https://api.fireworks.ai/inference/v1",
          context_window: 262_000,
          cost: { input: 0.95, output: 4 },
        },
      },
      prefix_hits: [
        {
          hash: chain[1],
          conversation_id: "c-flash",
          model,
          message_depth: 2,
          block_depth: 2,
          prompt_tokens: 2000,
          input_tokens: 0,
          cache_read_tokens: 2000,
          cache_write_tokens: 0,
          tool_choice_fp: fps.tool_choice_fp,
          response_format_fp: fps.response_format_fp,
          reason: "prior fireworks turn",
          updated_at: new Date().toISOString(),
        },
      ],
      evals: [],
    },
  });

  const response = await postChat(turn2);

  expect(response.status).toBe(200);
  const selectorPayload = JSON.parse(String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content));
  const estimate = selectorPayload.cost_estimates[0] as Record<string, number>;
  expect(estimate.warm_tokens).toBe(2000);
  expect(estimate.est_input_cost_usd).toBeCloseTo(
    (2000 * 0.03 + (estimate.est_prompt_tokens - 2000) * 0.14) / 1_000_000,
    12
  );
  // Billing uses the identical catalog rates the estimate was made with.
  expect(providerCalls[1]).toMatchObject({
    model,
    pricing: { input: 0.14, output: 0.28, cacheRead: 0.03, cacheWrite: 0 },
  });
});

test("heuristic routers without a config fail explicitly", async () => {
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      routing_strategy: "heuristic",
      evals: [],
    },
  });

  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });
  await Bun.sleep(0);

  expect(response.status).toBe(502);
  const body = await response.json();
  expect(body.error.code).toBe("heuristic_config_missing");
  expect(providerCalls).toHaveLength(0);
  expect(ingestPayloads).toHaveLength(1);
  expect(ingestPayloads[0].status).toBe("selector_error");
  expect(ingestPayloads[0].error_code).toBe("heuristic_config_missing");
});

test("custom routers restrict the selector to rule models ordered most expensive first", async () => {
  selectorResponse = {
    stopReason: "stop",
    content: [{ type: "text", text: JSON.stringify({ selected_model: "openai/gpt-5.5", reason: "planning phase" }) }],
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: ["openai/gpt-4.1-mini", "openai/gpt-5.5", "openai/gpt-6-cheap"],
      provider_keys: { openai: "sk-managed-openai" },
      provider_key_sources: { openai: "managed" },
      routing_strategy: "custom",
      custom_config: {
        rules: [
          { when: "implementation and refactors", use: "openai/gpt-4.1-mini" },
          { when: "planning and architecture", use: "openai/gpt-5.5" },
          { when: "implementation on retired model", use: "openai/gone-model" },
        ],
        default: "openai/gpt-4.1-mini",
      },
      model_prices: {
        "openai/gpt-5.5": { input: 5, output: 30 },
        "openai/gpt-4.1-mini": { input: 0.4, output: 1.6 },
        "openai/gpt-6-cheap": { input: 0.1, output: 0.4 },
      },
      evals: [],
    },
  });

  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "plan the billing refactor" }] });
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe("openai/gpt-5.5");
  expect(providerCalls).toHaveLength(2);
  expect(providerCalls[1]).toMatchObject({ model: "openai/gpt-5.5", apiKey: "sk-managed-openai" });

  // The selector sees only rule/default models, most expensive first, plus
  // the cost-ordered rules; the enabled-but-unreferenced model is excluded.
  const selectorPayload = JSON.parse(String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content));
  expect(selectorPayload.candidate_models).toEqual(["openai/gpt-5.5", "openai/gpt-4.1-mini"]);
  expect(selectorPayload.custom_rules).toEqual([
    { when: "planning and architecture", use: "openai/gpt-5.5" },
    { when: "implementation and refactors", use: "openai/gpt-4.1-mini" },
  ]);
  expect(selectorPayload.default_model).toBe("openai/gpt-4.1-mini");
  const systemPrompt = String((selectorRequests[0].messages as Array<Record<string, unknown>>)[0].content);
  expect(systemPrompt).toContain("custom_rules");

  expect(ingestPayloads).toHaveLength(1);
  const ingest = ingestPayloads[0];
  expect(ingest.status).toBe("completed");
  expect(ingest.selected_model).toBe("openai/gpt-5.5");
  const details = ingest.decision_details as Record<string, unknown>;
  expect(details.strategy).toBe("custom");
  expect(details.custom_rules).toMatchObject({
    dropped_rules: [{ when: "implementation on retired model", use: "openai/gone-model" }],
    fallback_all_candidates: false,
  });
  expect(ingest.selector).not.toBeNull();
});

test("custom routers honor different enabled thinking levels per model", async () => {
  selectorResponse = {
    stopReason: "stop",
    content: [
      {
        type: "text",
        text: JSON.stringify({
          selected_model: "openai/gpt-5.5",
          reason: "the high-thinking candidate",
        }),
      },
    ],
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: ["openai/gpt-4.1-mini", "openai/gpt-5.5"],
      provider_keys: { openai: "sk-managed-openai" },
      provider_key_sources: { openai: "managed" },
      routing_strategy: "custom",
      custom_config: {
        rules: [
          { when: "fast requests", use: "openai/gpt-4.1-mini" },
          { when: "hard requests", use: "openai/gpt-5.5" },
        ],
        default: "openai/gpt-4.1-mini",
      },
      default_reasoning_effort: "high",
      model_thinking_levels: {
        "openai/gpt-4.1-mini": ["off"],
        "openai/gpt-5.5": ["high"],
      },
      speculative_routing: false,
      evals: [],
    },
  });

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "analyze a difficult architecture" }],
  });

  expect(response.status).toBe(200);
  const selectorPayload = JSON.parse(
    String(
      (selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content,
    ),
  );
  expect(selectorPayload.candidate_models).toEqual(["openai/gpt-5.5"]);
  expect(selectorPayload.custom_rules).toEqual([
    { when: "hard requests", use: "openai/gpt-5.5" },
  ]);
  expect(selectorPayload.default_model).toBeNull();
  expect(providerCalls[1]).toMatchObject({
    model: "openai/gpt-5.5",
    apiKey: "sk-managed-openai",
    defaultReasoningEffort: "high",
  });
});

test("custom routers reject selector picks outside the rule models", async () => {
  selectorResponse = {
    stopReason: "stop",
    content: [{ type: "text", text: JSON.stringify({ selected_model: "openai/gpt-6-cheap", reason: "cheapest" }) }],
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: ["openai/gpt-4.1-mini", "openai/gpt-6-cheap"],
      provider_keys: { openai: "sk-managed-openai" },
      provider_key_sources: { openai: "managed" },
      routing_strategy: "custom",
      custom_config: {
        rules: [{ when: "everything", use: "openai/gpt-4.1-mini" }],
      },
      evals: [],
    },
  });

  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });
  await Bun.sleep(0);

  // gpt-6-cheap is enabled on the router but no rule names it, so the
  // selector cannot route to it.
  expect(response.status).toBe(502);
  const body = await response.json();
  expect(body.error.code).toBe("selector_invalid_model");
});

test("custom routers fail closed when no rule model is routable", async () => {
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: ["openai/gpt-4.1-mini"],
      provider_keys: { openai: "sk-managed-openai" },
      provider_key_sources: { openai: "managed" },
      routing_strategy: "custom",
      custom_config: {
        rules: [{ when: "planning", use: "openai/gone-from-catalog" }],
      },
      evals: [],
    },
  });

  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });
  await Bun.sleep(0);

  expect(response.status).toBe(502);
  const body = await response.json();
  expect(body.error.code).toBe("custom_no_routable_candidates");
  expect(selectorRequests).toHaveLength(0);
  expect(providerCalls).toHaveLength(0);
  expect(ingestPayloads).toHaveLength(1);
  expect(ingestPayloads[0].status).toBe("selector_error");
  expect(ingestPayloads[0].error_code).toBe("custom_no_routable_candidates");
  const details = ingestPayloads[0].decision_details as Record<string, unknown>;
  expect(details.custom_rules).toMatchObject({
    dropped_rules: [{ when: "planning", use: "openai/gone-from-catalog" }],
    fallback_all_candidates: false,
    no_routable_rule_models: true,
  });
});

test("custom routers without a config fail explicitly", async () => {
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      routing_strategy: "custom",
      evals: [],
    },
  });

  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });
  await Bun.sleep(0);

  expect(response.status).toBe(502);
  const body = await response.json();
  expect(body.error.code).toBe("custom_config_missing");
  expect(providerCalls).toHaveLength(0);
  expect(ingestPayloads).toHaveLength(1);
  expect(ingestPayloads[0].status).toBe("selector_error");
  expect(ingestPayloads[0].error_code).toBe("custom_config_missing");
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

test("agent-internal requests resolve routers with scoped runtime tokens and skip usage billing", async () => {
  globalThis.fetch = routerFetchMock({
    resolveBodyCheck: (body) => {
      expect(body.organization_id).toBe("org_agent");
      expect(body.api_key).toBeUndefined();
    },
    resolveResponse: {
      organization_id: "org_agent",
      enabled_models: ["openai/gpt-4.1-mini"],
      provider_keys: { openai: "sk-agent-openai" },
      provider_key_sources: { openai: "managed" },
      credit_exhausted: true,
    },
  });

  const response = await postChat(
    { model: "dari/routing", messages: [{ role: "user", content: "hello" }] },
    { Authorization: `Bearer ${runtimeRoutingToken({ organizationId: "org_agent" })}` },
  );

  expect(response.status).toBe(200);
  expect(providerCalls).toHaveLength(2);
  expect(providerCalls[0].apiKey).toBe("sk-selector");
  expect(providerCalls[1]).toMatchObject({ model: "openai/gpt-4.1-mini", apiKey: "sk-agent-openai" });
  expect(usageCalls).toHaveLength(0);
});

test("raw internal tokens do not impersonate agent organizations", async () => {
  globalThis.fetch = (async () => {
    throw new Error("raw internal tokens should be rejected before backend resolution");
  }) as unknown as typeof fetch;

  const response = await postChat(
    { model: "dari/routing", messages: [{ role: "user", content: "hello" }] },
    { Authorization: "Bearer internal-token", "X-Dari-Organization-Id": "org_agent" },
  );

  expect(response.status).toBe(401);
  expect(providerCalls).toHaveLength(0);
  expect(usageCalls).toHaveLength(0);
});

test("reports completed requests with a prefix entry and conversation id", async () => {
  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  const conversationId = response.headers.get("x-dari-conversation-id") ?? "";
  expect(conversationId).toBeTruthy();
  const body = await response.json();
  expect(body.dari_routing.conversation_id).toBe(conversationId);

  // Both the selector call and the provider call carry the conversation id
  // as pi-ai sessionId (OpenAI prompt_cache_key).
  expect(providerCalls).toHaveLength(2);
  expect(providerCalls[0].sessionId).toBe(conversationId);
  expect(providerCalls[1].sessionId).toBe(conversationId);

  expect(ingestPayloads).toHaveLength(1);
  const ingest = ingestPayloads[0];
  expect(ingest.status).toBe("completed");
  expect(ingest.organization_id).toBe("org_1");
  expect(ingest.router_id).toBe("rtr_managed");
  expect(ingest.conversation_id).toBe(conversationId);
  expect(ingest.zdr).toBe(false);
  expect(typeof ingest.client_request_json).toBe("string");
  expect(typeof ingest.client_response_json).toBe("string");
  const prefixEntry = ingest.prefix_entry as Record<string, unknown>;
  expect(prefixEntry.message_depth).toBe(2);
  expect(prefixEntry.model).toBe("openai/gpt-4.1-mini");
  expect(ingest.selected_provider).toBe("openai");
  const selector = ingest.selector as Record<string, unknown>;
  expect(typeof selector.prompt_json).toBe("string");
  const providerCall = ingest.provider_call as Record<string, unknown>;
  expect((providerCall.usage as Record<string, unknown>).input_tokens).toBe(4);
});

test("warm second turn reuses the conversation and reports the touched hash", async () => {
  const { optionsFingerprints, prefixChain } = await import("../context/fingerprint");
  const turn2 = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "next question" },
    ],
  };
  const chain = prefixChain("rtr_managed", turn2);
  const fps = optionsFingerprints(turn2);
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      prefix_hits: [
        {
          hash: chain[1],
          conversation_id: "c-abc",
          model: "openai/gpt-4.1-mini",
          message_depth: 2,
          prompt_tokens: 2000,
          input_tokens: 0,
          cache_read_tokens: 1500,
          cache_write_tokens: 500,
          tool_choice_fp: fps.tool_choice_fp,
          response_format_fp: fps.response_format_fp,
          reason: "fast",
          updated_at: new Date().toISOString(),
        },
      ],
    },
  });

  const response = await postChat(turn2);
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-conversation-id")).toBe("c-abc");

  const selectorPayload = JSON.parse(String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content));
  expect(selectorPayload.previous_decision).toEqual({ model: "openai/gpt-4.1-mini", reason: "fast" });
  expect(selectorPayload.cost_estimates[0]).toMatchObject({
    model: "openai/gpt-4.1-mini",
    warm_tokens: 1920,
  });

  expect(providerCalls[1].sessionId).toBe("c-abc");
  const ingest = ingestPayloads[0];
  expect(ingest.prefix_match_depth).toBe(2);
  expect(ingest.touched_prefix_hash).toBe(chain[1]);
  const prefixEntry = ingest.prefix_entry as Record<string, unknown>;
  expect(prefixEntry.conversation_id).toBe("c-abc");
  expect(prefixEntry.message_depth).toBe(4);
  // No reasoning_effort on the request and the model supports off, so the
  // entry records the omitted/off bucket.
  expect(prefixEntry.reasoning_bucket).toBe("off");
});

test("completed cache miss does not refresh a touched prefix hash", async () => {
  const { optionsFingerprints, prefixChain } = await import("../context/fingerprint");
  const turn2 = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "next question" },
    ],
  };
  const chain = prefixChain("rtr_managed", turn2);
  const fps = optionsFingerprints(turn2);
  providerUsageOverride = {
    input: 4,
    output: 2,
    cacheRead: 0,
    totalTokens: 6,
    cost: { input: 0.0004, output: 0.0002, cacheRead: 0, total: 0.0006 },
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      prefix_hits: [
        {
          hash: chain[1],
          conversation_id: "c-abc",
          model: "openai/gpt-4.1-mini",
          message_depth: 2,
          prompt_tokens: 2000,
          input_tokens: 0,
          cache_read_tokens: 1500,
          cache_write_tokens: 500,
          tool_choice_fp: fps.tool_choice_fp,
          response_format_fp: fps.response_format_fp,
          reasoning_bucket: "off",
          reason: "fast",
          updated_at: new Date().toISOString(),
        },
      ],
    },
  });

  const response = await postChat(turn2);
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  const ingest = ingestPayloads[0];
  expect(ingest.prefix_match_depth).toBe(2);
  expect(ingest.prefix_warm_tokens).toBe(1920);
  expect(ingest.touched_prefix_hash).toBeNull();
  expect((ingest.prefix_entry as Record<string, unknown>).cache_read_tokens).toBe(0);
});

test("selector prompt receives fixed-turn estimates for openai anthropic fireworks switch history", async () => {
  const { optionsFingerprints, prefixChain } = await import("../context/fingerprint");
  const candidates = ["openai/gpt-5.2", "anthropic/claude-sonnet-4-6", "fireworks/zai-org/GLM-5.2"];
  const turn = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "start" },
      { role: "assistant", content: "ready" },
      { role: "user", content: "continue with analysis" },
      { role: "assistant", content: "analysis done" },
      { role: "user", content: "run another step" },
      { role: "assistant", content: "step done" },
      { role: "user", content: "finish this workflow" },
    ],
  };
  const chain = prefixChain("rtr_managed", turn);
  const fps = optionsFingerprints(turn);
  const prefixHit = (hash: string, model: string, depth: number, promptTokens: number) => ({
    hash,
    conversation_id: "c-three-provider",
    model,
    message_depth: depth,
    block_depth: depth,
    prompt_tokens: promptTokens,
    input_tokens: 0,
    cache_read_tokens: 0,
    cache_write_tokens: 0,
    tool_choice_fp: fps.tool_choice_fp,
    response_format_fp: fps.response_format_fp,
    reason: `prior ${model}`,
    updated_at: new Date().toISOString(),
  });
  selectorResponse = {
    stopReason: "stop",
    content: [{ type: "text", text: JSON.stringify({ selected_model: "fireworks/zai-org/GLM-5.2", reason: "best fit" }) }],
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: candidates,
      provider_keys: {
        openai: "sk-openai",
        anthropic: "sk-anthropic",
        fireworks: "sk-fireworks",
      },
      provider_key_sources: {
        openai: "user",
        anthropic: "user",
        fireworks: "user",
      },
      model_prices: {
        "openai/gpt-5.2": { input: 1.75, output: 14, cached_input: 0.175, cache_write: 0 },
        "anthropic/claude-sonnet-4-6": { input: 3, output: 15, cached_input: 0.3, cache_write: 3.75 },
        "fireworks/zai-org/GLM-5.2": { input: 1.4, output: 4.4, cached_input: 0.14, cache_write: 0 },
      },
      prefix_hits: [
        prefixHit(chain[1], "openai/gpt-5.2", 2, 2048),
        prefixHit(chain[3], "anthropic/claude-sonnet-4-6", 4, 5000),
        prefixHit(chain[5], "fireworks/zai-org/GLM-5.2", 6, 1200),
      ],
      evals: [],
    },
  });

  const response = await postChat(turn);
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(providerCalls[0]).toMatchObject({ model: "openai/gpt-5.6-luna", apiKey: "sk-selector" });
  expect(providerCalls[1]).toMatchObject({ model: "fireworks/zai-org/GLM-5.2", apiKey: "sk-fireworks" });

  const selectorMessages = selectorRequests[0].messages as Array<Record<string, unknown>>;
  expect(String(selectorMessages[0].content)).toContain("fixed_turn_cost_estimate.total_cost_usd");
  const selectorPayload = JSON.parse(String(selectorMessages[1].content));
  expect(selectorPayload.candidate_models).toEqual(candidates);
  expect(selectorPayload.previous_decision).toEqual({
    model: "fireworks/zai-org/GLM-5.2",
    reason: "prior fireworks/zai-org/GLM-5.2",
  });

  const newTailTokens = Math.ceil(JSON.stringify([turn.messages[6]]).length / 4);
  const byModel = new Map(
    (selectorPayload.cost_estimates as Array<Record<string, unknown>>).map((item) => [item.model, item])
  );
  expect(byModel.get("openai/gpt-5.2")).toMatchObject({
    warm_tokens: 2048,
    est_prompt_tokens: 2048 + newTailTokens,
    fixed_turn_cost_estimate: {
      projected_turns: 10,
      output_tokens_per_turn: 2500,
      assumed_reasoning_effort: "medium",
    },
  });
  expect(byModel.get("anthropic/claude-sonnet-4-6")).toMatchObject({
    warm_tokens: 5000,
    est_prompt_tokens: 5000 + newTailTokens,
    fixed_turn_cost_estimate: {
      projected_turns: 10,
      output_tokens_per_turn: 2500,
      assumed_reasoning_effort: "medium",
    },
  });
  expect(byModel.get("fireworks/zai-org/GLM-5.2")).toMatchObject({
    warm_tokens: 1200,
    est_prompt_tokens: 1200 + newTailTokens,
    fixed_turn_cost_estimate: {
      projected_turns: 10,
      output_tokens_per_turn: 2500,
      assumed_reasoning_effort: "medium",
    },
  });
  for (const estimate of byModel.values()) {
    const fixed = estimate.fixed_turn_cost_estimate as Record<string, unknown>;
    expect(typeof fixed.total_cost_usd).toBe("number");
    expect(fixed.total_cost_usd as number).toBeGreaterThan(0);
  }
});

test("warm incumbent prunes fake-cheap cold switches from the selector and audits them", async () => {
  const { optionsFingerprints, prefixChain } = await import("../context/fingerprint");
  const incumbent = "openai/gpt-5.2";
  // Slightly cheaper sticker prices, but a cold start against the incumbent's
  // 50k warm tokens erases the saving.
  const fakeCheap = "openai/gpt-5.2-lite";
  const turn2 = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "next question" },
    ],
  };
  const chain = prefixChain("rtr_managed", turn2);
  const fps = optionsFingerprints(turn2);
  selectorResponse = {
    stopReason: "stop",
    content: [{ type: "text", text: JSON.stringify({ selected_model: incumbent, reason: "stay warm" }) }],
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: [incumbent, fakeCheap],
      provider_keys: { openai: "sk-managed-openai" },
      provider_key_sources: { openai: "managed" },
      model_prices: {
        [incumbent]: { input: 1.75, output: 14, cached_input: 0.175, cache_write: 0 },
        [fakeCheap]: { input: 1.6, output: 13, cached_input: 0.16, cache_write: 0 },
      },
      prefix_hits: [
        {
          hash: chain[1],
          conversation_id: "c-pruned",
          model: incumbent,
          message_depth: 2,
          block_depth: 2,
          prompt_tokens: 50_000,
          input_tokens: 0,
          cache_read_tokens: 50_000,
          cache_write_tokens: 0,
          tool_choice_fp: fps.tool_choice_fp,
          response_format_fp: fps.response_format_fp,
          reason: "prior turn",
          updated_at: new Date().toISOString(),
        },
      ],
      evals: [
        {
          id: "evl_bench",
          name: "Bench",
          description: null,
          min_score: 0,
          max_score: 100,
          source_kind: "user_upload",
          scores: [
            { model_id: incumbent, score: 71, notes: null },
            // A strong score for the pruned model must not leak into the
            // selector prompt as scorecard evidence.
            { model_id: fakeCheap, score: 92, notes: null },
          ],
        },
      ],
    },
  });

  const response = await postChat(turn2);
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe(incumbent);

  // The pruned candidate never reaches the selector prompt — not in the
  // candidate list, cost estimates, or eval scorecards.
  const selectorUserContent = String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content);
  expect(selectorUserContent).not.toContain("gpt-5.2-lite");
  const selectorPayload = JSON.parse(selectorUserContent);
  expect(selectorPayload.candidate_models).toEqual([incumbent]);
  expect((selectorPayload.cost_estimates as Array<Record<string, unknown>>).map((item) => item.model)).toEqual([
    incumbent,
  ]);
  expect(selectorPayload.imported_evals).toEqual([
    {
      id: "evl_bench",
      name: "Bench",
      description: null,
      min_score: 0,
      max_score: 100,
      source: "user_upload",
      scores: [{ model_id: incumbent, score: 71, notes: null }],
    },
  ]);
  expect(selectorPayload.previous_decision).toEqual({ model: incumbent, reason: "prior turn" });

  // ...but the removal is fully audited in decision_details.
  expect(ingestPayloads).toHaveLength(1);
  const details = ingestPayloads[0].decision_details as Record<string, unknown>;
  expect(details.strategy).toBe("slm");
  const pruning = details.candidate_pruning as Record<string, unknown>;
  expect(pruning.min_switch_savings_ratio).toBe(0.1);
  expect(pruning.incumbent_model).toBe(incumbent);
  expect(pruning.skip_reason).toBeNull();
  const pruned = pruning.pruned_candidates as Array<Record<string, unknown>>;
  expect(pruned).toHaveLength(1);
  expect(pruned[0].model).toBe(fakeCheap);
  expect(pruned[0].savings_ratio as number).toBeLessThanOrEqual(0.1);
  // Selector telemetry reflects exactly what the selector saw after pruning.
  const selectorIngest = ingestPayloads[0].selector as Record<string, unknown>;
  expect((selectorIngest.cost_estimates as Array<Record<string, unknown>>).map((item) => item.model)).toEqual([
    incumbent,
  ]);
});

test("warm 1M-token Fable incumbent still allows switching to cold GLM when fixed-turn savings clear threshold", async () => {
  const { optionsFingerprints, prefixChain } = await import("../context/fingerprint");
  const incumbent = "anthropic/claude-fable-5";
  const coldSwitch = "fireworks/zai-org/GLM-5.2";
  const turn2 = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "summarize the full archive" },
      { role: "assistant", content: "archive summary complete" },
      { role: "user", content: "now extract the concrete action items" },
    ],
  };
  const chain = prefixChain("rtr_managed", turn2);
  const fps = optionsFingerprints(turn2);
  modelMetadataById = {
    ...modelMetadataById,
    [incumbent]: {
      model: { id: "claude-fable-5", provider: "anthropic", api: "anthropic", reasoning: true },
      supportedThinkingLevels: ["medium", "high", "xhigh"],
    },
    [coldSwitch]: {
      model: {
        id: "accounts/fireworks/models/glm-5p2",
        provider: "fireworks",
        api: "openai-completions",
        reasoning: true,
      },
      supportedThinkingLevels: ["off", "low", "medium", "high"],
    },
  };
  selectorResponse = {
    stopReason: "stop",
    content: [{ type: "text", text: JSON.stringify({ selected_model: coldSwitch, reason: "glm is cheaper enough" }) }],
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: [incumbent, coldSwitch],
      provider_keys: { anthropic: "sk-anthropic", fireworks: "sk-fireworks" },
      provider_key_sources: { anthropic: "user", fireworks: "user" },
      model_prices: {
        [incumbent]: { input: 10, output: 50, cached_input: 1, cache_write: 12.5 },
        [coldSwitch]: { input: 1.4, output: 4.4, cached_input: 0.14, cache_write: 0 },
      },
      prefix_hits: [
        {
          hash: chain[1],
          conversation_id: "c-fable-1m",
          model: incumbent,
          message_depth: 2,
          block_depth: 2,
          prompt_tokens: 1_000_000,
          input_tokens: 0,
          cache_read_tokens: 1_000_000,
          cache_write_tokens: 0,
          tool_choice_fp: fps.tool_choice_fp,
          response_format_fp: fps.response_format_fp,
          reasoning_bucket: "medium",
          reason: "prior Fable turn",
          updated_at: new Date().toISOString(),
        },
      ],
      evals: [],
    },
  });

  const response = await postChat(turn2);
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe(coldSwitch);
  expect(providerCalls[1]).toMatchObject({ model: coldSwitch, apiKey: "sk-fireworks" });

  const selectorPayload = JSON.parse(
    String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content)
  );
  expect(selectorPayload.candidate_models).toEqual([incumbent, coldSwitch]);
  expect(selectorPayload.previous_decision).toEqual({ model: incumbent, reason: "prior Fable turn" });

  const byModel = new Map(
    (selectorPayload.cost_estimates as Array<Record<string, unknown>>).map((item) => [item.model, item])
  );
  const incumbentEstimate = byModel.get(incumbent) as Record<string, unknown>;
  const switchEstimate = byModel.get(coldSwitch) as Record<string, unknown>;
  expect(incumbentEstimate).toMatchObject({ warm_tokens: 1_000_000 });
  expect(switchEstimate).toMatchObject({ warm_tokens: 0 });
  const incumbentFixed = (incumbentEstimate.fixed_turn_cost_estimate as Record<string, number>).total_cost_usd;
  const switchFixed = (switchEstimate.fixed_turn_cost_estimate as Record<string, number>).total_cost_usd;
  expect(switchFixed).toBeLessThan(incumbentFixed * 0.9);

  const details = ingestPayloads[0].decision_details as Record<string, unknown>;
  const pruning = details.candidate_pruning as Record<string, unknown>;
  expect(pruning).toMatchObject({
    min_switch_savings_ratio: 0.1,
    incumbent_model: incumbent,
    skip_reason: null,
    pruned_candidates: [],
  });
});

test("zdr routers report metadata but never content", async () => {
  const { optionsFingerprints, prefixChain } = await import("../context/fingerprint");
  const turn2 = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "next" },
    ],
  };
  const chain = prefixChain("rtr_managed", turn2);
  const fps = optionsFingerprints(turn2);
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      zdr: true,
      prefix_hits: [
        {
          hash: chain[1],
          conversation_id: "c-zdr",
          model: "openai/gpt-4.1-mini",
          message_depth: 2,
          block_depth: 1,
          prompt_tokens: 2000,
          input_tokens: 0,
          cache_read_tokens: 1500,
          cache_write_tokens: 500,
          tool_choice_fp: fps.tool_choice_fp,
          response_format_fp: fps.response_format_fp,
          // A reason stored before the router toggled ZDR on.
          reason: "user asked about their medical records",
          updated_at: new Date().toISOString(),
        },
      ],
    },
  });

  const response = await postChat(turn2);
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  const ingest = ingestPayloads[0];
  expect(ingest.zdr).toBe(true);
  expect(ingest.client_request_json).toBeNull();
  expect(ingest.client_response_json).toBeNull();
  expect((ingest.selector as Record<string, unknown>).prompt_json).toBeNull();
  expect((ingest.selector as Record<string, unknown>).output_text).toBeNull();
  expect((ingest.selector as Record<string, unknown>).reason).toBeNull();
  // Content-free request shape is retained even under ZDR.
  expect((ingest.request_metadata as Record<string, unknown>).message_roles).toEqual([
    "user",
    "assistant",
    "user",
  ]);
  // The content-free prefix entry is still tracked.
  expect(ingest.prefix_entry).not.toBeNull();
  // A pre-ZDR stored reason is never fed back to the selector.
  const selectorPayload = JSON.parse(
    String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content),
  );
  expect(selectorPayload.previous_decision).toEqual({ model: "openai/gpt-4.1-mini", reason: "" });
});

test("selector failures report selector_error without a provider call", async () => {
  process.env.DARI_ROUTING_SELECTOR_API_KEY = "";
  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });
  await Bun.sleep(0);

  expect(response.status).toBe(500);
  expect(ingestPayloads).toHaveLength(1);
  expect(ingestPayloads[0].status).toBe("selector_error");
  expect(ingestPayloads[0].provider_call).toBeNull();
  expect(ingestPayloads[0].prefix_entry).toBeNull();
});

test("post-selector provider throws are still reported", async () => {
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: ["openai/gpt-4.1-mini"],
      provider_keys: {},
      provider_key_sources: { openai: "managed" },
    },
  });

  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });
  await Bun.sleep(0);

  // providerKeyForSelectedModel throws after a successful selector run.
  expect(response.status).toBe(401);
  expect(ingestPayloads).toHaveLength(1);
  expect(ingestPayloads[0].status).toBe("provider_error");
  expect(ingestPayloads[0].error_code).toBe("missing_provider_key");
  expect(ingestPayloads[0].selected_model).toBe("openai/gpt-4.1-mini");
});

test("switch-back touches the selected model's own hit and logs selector-visible evals", async () => {
  const { optionsFingerprints, prefixChain } = await import("../context/fingerprint");
  const turn = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "more" },
      { role: "assistant", content: "sure" },
      { role: "user", content: "next" },
    ],
  };
  const chain = prefixChain("rtr_managed", turn);
  const fps = optionsFingerprints(turn);
  const hit = (hash: string, model: string, depth: number) => ({
    hash,
    conversation_id: "c-sb",
    model,
    message_depth: depth,
    block_depth: depth - 1,
    prompt_tokens: 1000 * depth,
    input_tokens: 0,
    cache_read_tokens: 0,
    cache_write_tokens: 0,
    tool_choice_fp: fps.tool_choice_fp,
    response_format_fp: fps.response_format_fp,
    reason: "r",
    updated_at: new Date().toISOString(),
  });
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      // Both models are selectable, so the deeper anthropic hit could have
      // been chosen; touching the selected model's own shallower hit is the
      // discriminating behavior.
      enabled_models: ["openai/gpt-4.1-mini", "anthropic/claude-sonnet-4-5"],
      provider_keys: { openai: "sk-managed-openai", anthropic: "sk-managed-anthropic" },
      provider_key_sources: { openai: "managed", anthropic: "managed" },
      evals: [
        {
          id: "evl_sb",
          name: "Bench",
          description: null,
          min_score: 0,
          max_score: 100,
          source_kind: "user_upload",
          scores: [],
        },
      ],
      prefix_hits: [
        // Selected model's own hit (shallower) and a deeper hit from another model.
        hit(chain[1], "openai/gpt-4.1-mini", 2),
        hit(chain[3], "anthropic/claude-sonnet-4-5", 4),
      ],
    },
  });

  const response = await postChat(turn);
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  const ingest = ingestPayloads[0];
  // The selected model's own (shallower) entry is the one whose provider
  // cache was read, so that is the touched hash — not the global deepest.
  expect(ingest.touched_prefix_hash).toBe(chain[1]);
  expect((ingest.selector as Record<string, unknown>).evals).toEqual([]);
});

test("streamed completions report completed with a prefix entry", async () => {
  streamEvents = () =>
    (async function* () {
      yield { type: "text_delta", delta: "hello" };
      yield {
        type: "done",
        message: {
          stopReason: "stop",
          usage: { input: 4, output: 2, totalTokens: 6 },
          content: [{ type: "text", text: "hello" }],
        },
      };
    })();

  const response = await postChat({ model: "dari/routing", stream: true, messages: [{ role: "user", content: "hello" }] });

  expect(response.status).toBe(200);
  expect(response.headers.get("content-type")).toBe("text/event-stream");
  const text = await response.text();
  expect(text).toContain('"content":"hello"');
  expect(text).toContain("data: [DONE]");
  await Bun.sleep(0);

  expect(ingestPayloads).toHaveLength(1);
  const ingest = ingestPayloads[0];
  expect(ingest.status).toBe("completed");
  expect(ingest.stream).toBe(true);
  // The log's response body is reconstructed from the final stream message.
  expect(String(ingest.client_response_json)).toContain("hello");
  expect(ingest.prefix_entry).not.toBeNull();
  expect((ingest.provider_call as Record<string, unknown>).usage).toMatchObject({ input_tokens: 4 });
});

test("client disconnects mid-stream report aborted without a prefix entry", async () => {
  let release: () => void = () => {};
  streamEvents = () =>
    (async function* () {
      yield { type: "text_delta", delta: "hel" };
      // Hold the stream open until the test releases it so cancel() wins.
      await new Promise<void>((resolve) => {
        release = resolve;
      });
    })();

  const response = await postChat({ model: "dari/routing", stream: true, messages: [{ role: "user", content: "hello" }] });
  expect(response.status).toBe(200);
  const reader = response.body!.getReader();
  await reader.read();
  await reader.cancel();
  release();
  await Bun.sleep(0);

  expect(ingestPayloads).toHaveLength(1);
  const ingest = ingestPayloads[0];
  expect(ingest.status).toBe("aborted");
  expect(ingest.error_code).toBe("client_disconnected");
  // The reply never fully reached the client, so no prefix entry is recorded.
  expect(ingest.prefix_entry).toBeNull();
});

test("client disconnect after the provider finishes still reports completed", async () => {
  let release: () => void = () => {};
  streamEvents = () =>
    (async function* () {
      yield { type: "text_delta", delta: "hello" };
      yield {
        type: "done",
        message: {
          stopReason: "stop",
          usage: { input: 4, output: 2, totalTokens: 6 },
          content: [{ type: "text", text: "hello" }],
        },
      };
      // Keep the stream open past done so cancel() races the finally path.
      await new Promise<void>((resolve) => {
        release = resolve;
      });
    })();

  const response = await postChat({ model: "dari/routing", stream: true, messages: [{ role: "user", content: "hello" }] });
  expect(response.status).toBe(200);
  // Read until the finish chunk (enqueued after the done event recorded the
  // final message), then disconnect before the stream closes.
  const reader = response.body!.getReader();
  const decoder = new TextDecoder();
  let seen = "";
  while (!seen.includes('"finish_reason":"stop"')) {
    const { value, done } = await reader.read();
    if (done) break;
    seen += decoder.decode(value);
  }
  await reader.cancel();
  release();
  await Bun.sleep(0);

  // The generation finished and was billed before the disconnect, so the
  // outcome is completed (with usage and a prefix entry), not aborted.
  expect(ingestPayloads).toHaveLength(1);
  const ingest = ingestPayloads[0];
  expect(ingest.status).toBe("completed");
  expect(ingest.prefix_entry).not.toBeNull();
  expect((ingest.provider_call as Record<string, unknown>).usage).toMatchObject({ input_tokens: 4 });
});

test("streams that end without a done event report provider_error, not aborted", async () => {
  streamEvents = () =>
    (async function* () {
      yield { type: "text_delta", delta: "par" };
      // Iterator ends with no done event.
    })();

  const response = await postChat({ model: "dari/routing", stream: true, messages: [{ role: "user", content: "hello" }] });
  expect(response.status).toBe(200);
  await response.text();
  await Bun.sleep(0);

  expect(ingestPayloads).toHaveLength(1);
  expect(ingestPayloads[0].status).toBe("provider_error");
  expect(ingestPayloads[0].error_code).toBe("provider_execution_failed");
});

test("provider errors mid-stream report provider_error", async () => {
  streamEvents = () =>
    (async function* () {
      yield { type: "text_delta", delta: "par" };
      yield {
        type: "error",
        error: {
          stopReason: "error",
          errorMessage: "model rejected sk-streamsecret9876",
          content: [],
        },
      };
    })();

  const response = await postChat({ model: "dari/routing", stream: true, messages: [{ role: "user", content: "hello" }] });
  expect(response.status).toBe(200);
  await response.text();
  await Bun.sleep(0);

  expect(ingestPayloads).toHaveLength(1);
  const ingest = ingestPayloads[0];
  expect(ingest.status).toBe("provider_error");
  expect(ingest.error_code).toBe("provider_execution_failed");
  expect(String(ingest.error_message)).toContain("sk-…");
  expect(String(ingest.error_message)).not.toContain("sk-streamsecret");
  expect(ingest.prefix_entry).toBeNull();
});

test("provider failures report scrubbed error detail", async () => {
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: ["openai/gpt-4.1-mini"],
      provider_keys: { openai: "sk-fail" },
      provider_key_sources: { openai: "managed" },
    },
  });

  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });
  await Bun.sleep(0);

  expect(response.status).toBe(502);
  expect(ingestPayloads).toHaveLength(1);
  const ingest = ingestPayloads[0];
  expect(ingest.status).toBe("provider_error");
  expect(String(ingest.error_message)).toContain("sk-…");
  expect(String(ingest.error_message)).not.toContain("sk-verysecretkey");
});

test("managed-key API requests bill usage to the organization", async () => {
  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });

  expect(response.status).toBe(200);
  expect(usageCalls).toHaveLength(1);
  expect(usageCalls[0].token).toBe("internal-token");
  expect(usageCalls[0].body).toMatchObject({
    organization_id: "org_1",
    router_id: "rtr_managed",
    provider: "openai",
    model: "openai/gpt-4.1-mini",
    provider_request_id: "resp_provider_1",
    input_tokens: 4,
    cached_input_tokens: 1,
    output_tokens: 2,
    input_cost_usd: "0.0004",
    cached_input_cost_usd: "0.0001",
    output_cost_usd: "0.0002",
    total_cost_usd: "0.0007",
  });
});

test("user-key API requests are not billed to organization credits", async () => {
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      provider_keys: { openai: "sk-user-openai" },
      provider_key_sources: { openai: "user" },
      evals: [],
    },
  });

  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });

  expect(response.status).toBe(200);
  expect(usageCalls).toHaveLength(0);
});

test("managed-key API requests are rejected when credits are exhausted, before the selector runs", async () => {
  globalThis.fetch = routerFetchMock({
    resolveResponse: { ...routerBase, credit_exhausted: true, evals: [] },
  });

  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });

  expect(response.status).toBe(402);
  const body = await response.json();
  expect(body.error.code).toBe("credit_exhausted");
  expect(usageCalls).toHaveLength(0);
  expect(providerCalls).toHaveLength(0);
});

test("exhausted credits do not gate or bill user-key selections on mixed routers", async () => {
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      enabled_models: ["openai/gpt-4.1-mini", "anthropic/claude-sonnet-4-6"],
      provider_keys: { openai: "sk-user-openai", anthropic: "sk-managed-anthropic" },
      provider_key_sources: { openai: "user", anthropic: "managed" },
      credit_exhausted: true,
      evals: [],
    },
  });

  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-provider-key-source")).toBe("user");
  expect(usageCalls).toHaveLength(0);
  expect(providerCalls.at(-1)).toMatchObject({ model: "openai/gpt-4.1-mini", apiKey: "sk-user-openai" });
});

test("errored streams are not billed", async () => {
  streamEvents = () =>
    (async function* () {
      yield { type: "text_delta", delta: "par" };
      yield { type: "done", message: { stopReason: "error", responseId: "resp_err_1", usage: { input: 8, output: 1, cost: { total: 0.001 } } } };
    })();

  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }], stream: true });

  expect(response.status).toBe(200);
  await response.text();
  await Bun.sleep(0);
  expect(usageCalls).toHaveLength(0);
});

test("streams with duplicate done events bill exactly once", async () => {
  const doneEvent = {
    type: "done",
    message: {
      stopReason: "stop",
      responseId: "resp_dup_1",
      usage: { input: 8, output: 3, totalTokens: 11, cost: { input: 0.0008, output: 0.0003, total: 0.0011 } },
    },
  };
  streamEvents = () =>
    (async function* () {
      yield { type: "text_delta", delta: "hi" };
      yield doneEvent;
      yield doneEvent;
    })();

  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }], stream: true });

  expect(response.status).toBe(200);
  await response.text();
  await Bun.sleep(0);
  expect(usageCalls).toHaveLength(1);
  expect(usageCalls[0].body.provider_request_id).toBe("resp_dup_1");
});

test("streaming managed-key API requests bill usage after the stream completes", async () => {
  streamEvents = () =>
    (async function* () {
      yield { type: "text_delta", delta: "hel" };
      yield { type: "text_delta", delta: "lo" };
      yield {
        type: "done",
        message: {
          stopReason: "stop",
          responseId: "resp_stream_1",
          usage: { input: 8, output: 3, totalTokens: 11, cost: { input: 0.0008, output: 0.0003, total: 0.0011 } },
        },
      };
    })();

  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }], stream: true });

  expect(response.status).toBe(200);
  const text = await response.text();
  expect(text).toContain("data: [DONE]");
  await Bun.sleep(0);
  expect(usageCalls).toHaveLength(1);
  expect(usageCalls[0].body).toMatchObject({
    organization_id: "org_1",
    provider_request_id: "resp_stream_1",
    input_tokens: 8,
    output_tokens: 3,
    total_cost_usd: "0.0011",
  });
});
