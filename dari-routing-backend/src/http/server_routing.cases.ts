import { expect, test } from "bun:test";

import {
  originalFetch,
  postChat,
  postResponses,
  routerBase,
  routerFetchMock,
  runtimeRoutingToken,
  startServer,
  testState,
} from "./server_test_fixture";

test("chat completions use resolved managed provider keys for selected models", async () => {
  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe("openai/gpt-4.1-mini");
  expect(response.headers.get("x-dari-provider-key-source")).toBe("managed");
  const body = await response.json();
  expect(body.dari_routing).toMatchObject({ selected_model: "openai/gpt-4.1-mini", reasoning_effort: "off" });
  expect(body.choices[0].message.content).toBe("hello");
  expect(testState.providerCalls).toHaveLength(2);
  expect(testState.providerCalls[0].apiKey).toBe("sk-selector");
  expect(testState.providerCalls[1]).toMatchObject({ model: "openai/gpt-4.1-mini", apiKey: "sk-managed-openai" });
});

test("chat completions continue when selector omits reason", async () => {
  testState.selectorResponse = {
    stopReason: "stop",
    content: [{ type: "text", text: JSON.stringify({ selected_model: "openai/gpt-4.1-mini", reasoning_effort: "off" }) }],
  };

  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });

  expect(response.status).toBe(200);
  const body = await response.json();
  expect(body.dari_routing).toMatchObject({
    selected_model: "openai/gpt-4.1-mini",
    reasoning_effort: "off",
    reason: "Selector selected openai/gpt-4.1-mini/off; no reason was provided.",
  });
  expect(testState.providerCalls).toHaveLength(2);
  expect(testState.providerCalls[1]).toMatchObject({ model: "openai/gpt-4.1-mini", apiKey: "sk-managed-openai" });
});

test("retries the primary model before falling back to a different provider", async () => {
  testState.providerSoftErrorCountByModel["openai/gpt-4.1-mini"] = 2;
  selectOpenAIWithAnthropicFallback();
  globalThis.fetch = routerFetchMock({
    resolveResponse: fallbackRouter({
      primary_retries: 1,
    }),
  });

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "debug this" }],
  });

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe(
    "anthropic/claude-sonnet-4-6",
  );
  const body = await response.json();
  expect(body.dari_routing).toMatchObject({
    selected_model: "anthropic/claude-sonnet-4-6",
    reasoning_effort: "medium",
  });
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "openai/gpt-5.6-luna",
    "openai/gpt-4.1-mini",
    "openai/gpt-4.1-mini",
    "anthropic/claude-sonnet-4-6",
  ]);
  expect(testState.ingestPayloads[0]).toMatchObject({
    status: "completed",
    selected_model: "anthropic/claude-sonnet-4-6",
    decision_details: {
      fallback_model: "anthropic/claude-sonnet-4-6",
      provider_attempts: [
        {
          model: "openai/gpt-4.1-mini",
          role: "primary",
          attempt: 1,
          outcome: "retryable_error",
        },
        {
          model: "openai/gpt-4.1-mini",
          role: "primary",
          attempt: 2,
          outcome: "retryable_error",
        },
        {
          model: "anthropic/claude-sonnet-4-6",
          role: "fallback",
          attempt: 1,
          outcome: "completed",
        },
      ],
    },
  });
});

test("omitted fallback setting keeps fallback enabled", async () => {
  testState.providerSoftErrorCountByModel["openai/gpt-4.1-mini"] = 1;
  selectOpenAIWithAnthropicFallback();
  globalThis.fetch = routerFetchMock({
    resolveResponse: fallbackRouter({
      primary_retries: 0,
      model_fallback_enabled: undefined,
    }),
  });

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "debug this" }],
  });

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe(
    "anthropic/claude-sonnet-4-6",
  );
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "openai/gpt-5.6-luna",
    "openai/gpt-4.1-mini",
    "anthropic/claude-sonnet-4-6",
  ]);
});

test("terminal primary failures skip retries and continue to fallback", async () => {
  selectOpenAIWithAnthropicFallback();
  globalThis.fetch = routerFetchMock({
    resolveResponse: fallbackRouter({
      provider_keys: { openai: "sk-fail", anthropic: "sk-anthropic" },
      primary_retries: 2,
    }),
  });

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "debug this" }],
  });

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe(
    "anthropic/claude-sonnet-4-6",
  );
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "openai/gpt-5.6-luna",
    "openai/gpt-4.1-mini",
    "anthropic/claude-sonnet-4-6",
  ]);
  expect(testState.ingestPayloads[0]).toMatchObject({
    status: "completed",
    selected_model: "anthropic/claude-sonnet-4-6",
    decision_details: {
      provider_attempts: [
        {
          model: "openai/gpt-4.1-mini",
          role: "primary",
          attempt: 1,
          outcome: "terminal_error",
        },
        {
          model: "anthropic/claude-sonnet-4-6",
          role: "fallback",
          attempt: 1,
          outcome: "completed",
        },
      ],
    },
  });
});

test("terminal stream setup failures skip retries and continue to fallback", async () => {
  testState.providerThrowOnceByModel["openai/gpt-4.1-mini"] = new Error(
    "401 invalid API key",
  );
  selectOpenAIWithAnthropicFallback();
  globalThis.fetch = routerFetchMock({
    resolveResponse: fallbackRouter({ primary_retries: 2 }),
  });

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "debug this" }],
    stream: true,
  });
  await response.text();

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe(
    "anthropic/claude-sonnet-4-6",
  );
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "openai/gpt-5.6-luna",
    "openai/gpt-4.1-mini",
    "anthropic/claude-sonnet-4-6",
  ]);
  expect(testState.ingestPayloads[0]).toMatchObject({
    status: "completed",
    selected_model: "anthropic/claude-sonnet-4-6",
    decision_details: {
      provider_attempts: [
        {
          model: "openai/gpt-4.1-mini",
          role: "primary",
          attempt: 1,
          outcome: "terminal_error",
        },
        {
          model: "anthropic/claude-sonnet-4-6",
          role: "fallback",
          attempt: 1,
          outcome: "completed",
        },
      ],
    },
  });
});

test("stream setup exhaustion attributes failure to the final fallback", async () => {
  testState.providerThrowOnceByModel["openai/gpt-4.1-mini"] = new Error(
    "primary network error",
  );
  testState.providerThrowOnceByModel["anthropic/claude-sonnet-4-6"] = new Error(
    "fallback network error",
  );
  selectOpenAIWithAnthropicFallback();
  globalThis.fetch = routerFetchMock({
    resolveResponse: fallbackRouter({
      primary_retries: 0,
    }),
  });

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "debug this" }],
    stream: true,
  });

  expect(response.status).toBe(502);
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "openai/gpt-5.6-luna",
    "openai/gpt-4.1-mini",
    "anthropic/claude-sonnet-4-6",
  ]);
  expect(testState.ingestPayloads[0]).toMatchObject({
    status: "provider_error",
    selected_model: "anthropic/claude-sonnet-4-6",
    decision_details: {
      provider_attempts: [
        {
          model: "openai/gpt-4.1-mini",
          role: "primary",
          attempt: 1,
          outcome: "retryable_error",
        },
        {
          model: "anthropic/claude-sonnet-4-6",
          role: "fallback",
          attempt: 1,
          outcome: "retryable_error",
        },
      ],
    },
  });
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
  const selectorPayload = JSON.parse(String((testState.selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content));
  expect(selectorPayload.imported_evals).toEqual([
    {
      id: "evl_swe",
      name: "SWE-bench Verified",
      description: "Resolved tasks.",
      min_score: 0,
      max_score: 100,
      scores: [
        {
          model_id: "openai/gpt-4.1-mini",
          thinking_level: "off",
          score: 67,
          notes: "fast",
        },
        {
          model_id: "anthropic/claude-sonnet-4-6",
          thinking_level: "medium",
          score: 81,
          notes: null,
        },
        {
          model_id: "anthropic/claude-sonnet-4-6",
          thinking_level: "high",
          score: 81,
          notes: null,
        }
      ],
    },
  ]);
});

test("filters reasoning-incompatible candidates before selector routing", async () => {
  testState.selectorResponse = {
    stopReason: "stop",
    content: [
      {
        type: "text",
        text: JSON.stringify({
          selected_model: "fireworks/deepseek-ai/DeepSeek-V4-Pro",
          reasoning_effort: "high",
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
  const selectorPayload = JSON.parse(String((testState.selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content));
  expect(selectorPayload.candidate_pairs).toEqual([
    { model: "fireworks/deepseek-ai/DeepSeek-V4-Pro", thinking_level: "high" },
  ]);
  expect(testState.providerCalls[1]).toMatchObject({
    model: "fireworks/deepseek-ai/DeepSeek-V4-Pro",
    apiKey: "sk-fireworks",
  });
});

test("filters text-only candidates before selector routing for image requests", async () => {
  testState.selectorResponse = {
    stopReason: "stop",
    content: [
      {
        type: "text",
        text: JSON.stringify({ selected_model: "openai/gpt-4.1-mini", reasoning_effort: "off", reason: "accepts image input" }),
      },
    ],
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: ["openai/gpt-4.1-mini", "fireworks/deepseek-ai/DeepSeek-V4-Pro"],
      provider_keys: { openai: "sk-managed-openai", fireworks: "sk-fireworks" },
      provider_key_sources: { openai: "managed", fireworks: "user" },
      evals: [],
    },
  });

  const response = await postResponses({
    model: "dari/routing",
    input: [{
      role: "user",
      content: [
        { type: "input_text", text: "describe this" },
        { type: "input_image", image_url: "data:image/png;base64,aGVsbG8=" },
      ],
    }],
  });

  expect(response.status).toBe(200);
  const selectorPayload = JSON.parse(String((testState.selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content));
  expect(selectorPayload.candidate_pairs).toEqual([
    { model: "openai/gpt-4.1-mini", thinking_level: "off" },
  ]);
  expect(testState.providerCalls[1]).toMatchObject({ model: "openai/gpt-4.1-mini", apiKey: "sk-managed-openai" });
});

test("rejects image requests when no enabled model accepts image input", async () => {
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: ["fireworks/deepseek-ai/DeepSeek-V4-Pro"],
      provider_keys: { fireworks: "sk-fireworks" },
      provider_key_sources: { fireworks: "user" },
      evals: [],
    },
  });

  const response = await postChat({
    model: "dari/routing",
    messages: [{
      role: "user",
      content: [
        { type: "text", text: "describe this" },
        { type: "image_url", image_url: { url: "data:image/png;base64,aGVsbG8=" } },
      ],
    }],
  });

  expect(response.status).toBe(400);
  expect(await response.json()).toMatchObject({
    error: { code: "unsupported_input_modality" },
  });
  expect(testState.providerCalls).toHaveLength(0);
  expect(testState.selectorRequests).toHaveLength(0);
});

test("filters provider APIs that cannot carry structured output before selector routing", async () => {
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: ["anthropic/claude-sonnet-4-6", "openai/gpt-4.1-mini"],
      provider_keys: { anthropic: "sk-anthropic", openai: "sk-managed-openai" },
      provider_key_sources: { anthropic: "user", openai: "managed" },
      evals: [],
    },
  });

  const response = await postResponses({
    model: "dari/routing",
    input: "return JSON",
    text: { format: { type: "json_schema", name: "result", schema: { type: "object" } } },
  });

  expect(response.status).toBe(200);
  const selectorPayload = JSON.parse(String((testState.selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content));
  expect(selectorPayload.candidate_pairs).toEqual([
    { model: "openai/gpt-4.1-mini", thinking_level: "off" },
  ]);
  expect(testState.providerCalls[1]).toMatchObject({ model: "openai/gpt-4.1-mini" });
});

test("rejects structured output when no enabled provider API can carry it", async () => {
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: ["anthropic/claude-sonnet-4-6"],
      provider_keys: { anthropic: "sk-anthropic" },
      provider_key_sources: { anthropic: "user" },
      evals: [],
    },
  });

  const response = await postResponses({
    model: "dari/routing",
    input: "return JSON",
    text: { format: { type: "json_schema", name: "result", schema: { type: "object" } } },
  });

  expect(response.status).toBe(400);
  expect(await response.json()).toMatchObject({
    error: { code: "unsupported_response_format", param: "response_format" },
  });
  expect(testState.providerCalls).toHaveLength(0);
  expect(testState.selectorRequests).toHaveLength(0);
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
  testState.selectorResponse = {
    stopReason: "stop",
    content: [
      {
        type: "text",
        text: JSON.stringify({
          selected_model: "fireworks/deepseek-ai/DeepSeek-V4-Pro",
          reasoning_effort: "high",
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
  const selectorPayload = JSON.parse(String((testState.selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content));
  expect(selectorPayload.candidate_pairs).toEqual([
    { model: "fireworks/deepseek-ai/DeepSeek-V4-Pro", thinking_level: "high" },
  ]);
  expect(selectorPayload.previous_decision).toBeNull();
  expect(testState.providerCalls[1]).toMatchObject({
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
  expect(testState.providerCalls).toHaveLength(0);
  expect(testState.selectorRequests).toHaveLength(0);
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
  expect(testState.providerCalls).toHaveLength(1);
  expect(testState.providerCalls[0]).toMatchObject({ model: "openai/gpt-4.1-mini", apiKey: "sk-managed-openai" });
  // The conversation id still rides along as pi-ai sessionId.
  expect(testState.providerCalls[0].sessionId).toBe(body.dari_routing.conversation_id);

  // Heuristic requests are logged like SLM ones: completed status, the
  // strategy in decision_details, no selector run, and a prefix entry.
  expect(testState.ingestPayloads).toHaveLength(1);
  const ingest = testState.ingestPayloads[0];
  expect(ingest.status).toBe("completed");
  expect(ingest.selected_model).toBe("openai/gpt-4.1-mini");
  expect(ingest.decision_details).toEqual({
    strategy: "heuristic",
    selected_reasoning_effort: "off",
    next_reasoning_effort: "off",
    provider_attempts: [
      {
        model: "openai/gpt-4.1-mini",
        reasoning_effort: "off",
        role: "primary",
        attempt: 1,
        outcome: "completed",
      },
    ],
  });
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
  expect(testState.providerCalls).toHaveLength(1);
  expect(testState.providerCalls[0]).toMatchObject({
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
  testState.selectorResponse = {
    stopReason: "stop",
    content: [{ type: "text", text: JSON.stringify({ selected_model: model, reasoning_effort: "off", reason: "catalog model" }) }],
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
  expect(testState.providerCalls[1]).toMatchObject({
    model,
    apiKey: "sk-fireworks",
    // No published cached rate: cached buckets bill at the input rate,
    // never for free.
    pricing: { input: 2, output: 8, cacheRead: 2, cacheWrite: 2 },
  });
  const selectorPayload = JSON.parse(String((testState.selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content));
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
  testState.selectorResponse = {
    stopReason: "stop",
    content: [{ type: "text", text: JSON.stringify({ selected_model: model, reasoning_effort: "off", reason: "warm fireworks" }) }],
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
          supported_thinking_levels: ["off", "low", "medium", "high"],
          average_output_tokens: {
            off: 1200,
            low: 1800,
            medium: 2500,
            high: 4000,
          },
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
  const selectorPayload = JSON.parse(String((testState.selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content));
  const estimate = selectorPayload.cost_estimates[0] as Record<string, number>;
  expect(estimate.warm_tokens).toBe(2000);
  expect(estimate.est_input_cost_usd).toBeCloseTo(
    (2000 * 0.03 + (estimate.est_prompt_tokens - 2000) * 0.14) / 1_000_000,
    12
  );
  // Billing uses the identical catalog rates the estimate was made with.
  expect(testState.providerCalls[1]).toMatchObject({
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
  expect(testState.providerCalls).toHaveLength(0);
  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0].status).toBe("selector_error");
  expect(testState.ingestPayloads[0].error_code).toBe("heuristic_config_missing");
});

test("custom routers restrict the selector to rule models ordered most expensive first", async () => {
  testState.selectorResponse = {
    stopReason: "stop",
    content: [{ type: "text", text: JSON.stringify({ selected_model: "openai/gpt-5.5", reasoning_effort: "high", reason: "planning phase" }) }],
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
          { when: "implementation and refactors", use: "openai/gpt-4.1-mini", thinking_level: "off" },
          { when: "planning and architecture", use: "openai/gpt-5.5", thinking_level: "high" },
          { when: "implementation on retired model", use: "openai/gone-model", thinking_level: "off" },
        ],
        default: "openai/gpt-4.1-mini",
        default_thinking_level: "off",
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
  expect(testState.providerCalls).toHaveLength(2);
  expect(testState.providerCalls[1]).toMatchObject({ model: "openai/gpt-5.5", apiKey: "sk-managed-openai" });

  // The selector sees only rule/default models, most expensive first, plus
  // the cost-ordered rules; the enabled-but-unreferenced model is excluded.
  const selectorPayload = JSON.parse(String((testState.selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content));
  expect(selectorPayload.candidate_pairs).toEqual([
    { model: "openai/gpt-5.5", thinking_level: "high" },
    { model: "openai/gpt-4.1-mini", thinking_level: "off" },
  ]);
  expect(selectorPayload.custom_rules).toEqual([
    { when: "planning and architecture", use: "openai/gpt-5.5", thinking_level: "high" },
    { when: "implementation and refactors", use: "openai/gpt-4.1-mini", thinking_level: "off" },
  ]);
  expect(selectorPayload.default_target).toEqual({
    model: "openai/gpt-4.1-mini",
    thinking_level: "off",
  });
  const systemPrompt = String((testState.selectorRequests[0].messages as Array<Record<string, unknown>>)[0].content);
  expect(systemPrompt).toContain("custom_rules");

  expect(testState.ingestPayloads).toHaveLength(1);
  const ingest = testState.ingestPayloads[0];
  expect(ingest.status).toBe("completed");
  expect(ingest.selected_model).toBe("openai/gpt-5.5");
  const details = ingest.decision_details as Record<string, unknown>;
  expect(details.strategy).toBe("custom");
  expect(details.custom_rules).toMatchObject({
    dropped_rules: [{ when: "implementation on retired model", use: "openai/gone-model", thinking_level: "off" }],
    fallback_all_candidates: false,
  });
  expect(details.candidate_pruning).toMatchObject({
    skip_reason: "no_previous_decision",
    pruned_candidates: [],
  });
  expect((details.custom_rules as Record<string, unknown>).pruning).toBeUndefined();
  expect(ingest.selector).not.toBeNull();
});

test("custom routers honor different enabled thinking levels per model", async () => {
  testState.selectorResponse = {
    stopReason: "stop",
    content: [
      {
        type: "text",
        text: JSON.stringify({
          selected_model: "openai/gpt-5.5",
          reasoning_effort: "high",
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
          { when: "fast requests", use: "openai/gpt-4.1-mini", thinking_level: "off" },
          { when: "hard requests", use: "openai/gpt-5.5", thinking_level: "high" },
        ],
        default: "openai/gpt-4.1-mini",
        default_thinking_level: "off",
      },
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
    String((testState.selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content),
  );
  expect(selectorPayload.candidate_pairs).toEqual([
    { model: "openai/gpt-4.1-mini", thinking_level: "off" },
    { model: "openai/gpt-5.5", thinking_level: "high" },
  ]);
  expect(selectorPayload.custom_rules).toEqual([
    { when: "fast requests", use: "openai/gpt-4.1-mini", thinking_level: "off" },
    { when: "hard requests", use: "openai/gpt-5.5", thinking_level: "high" },
  ]);
  expect(selectorPayload.default_target).toEqual({
    model: "openai/gpt-4.1-mini",
    thinking_level: "off",
  });
  expect(testState.providerCalls[1]).toMatchObject({
    model: "openai/gpt-5.5",
    selectedReasoningEffort: "high",
  });
});

test("custom routers reject selector picks outside the rule models", async () => {
  testState.selectorResponse = {
    stopReason: "stop",
    content: [{ type: "text", text: JSON.stringify({ selected_model: "openai/gpt-6-cheap", reasoning_effort: "off", reason: "cheapest" }) }],
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: ["openai/gpt-4.1-mini", "openai/gpt-6-cheap"],
      provider_keys: { openai: "sk-managed-openai" },
      provider_key_sources: { openai: "managed" },
      routing_strategy: "custom",
      custom_config: {
        rules: [{ when: "everything", use: "openai/gpt-4.1-mini", thinking_level: "off" }],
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
  expect(body.error.code).toBe("selector_invalid_candidate");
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
        rules: [{ when: "planning", use: "openai/gone-from-catalog", thinking_level: "off" }],
      },
      evals: [],
    },
  });

  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });
  await Bun.sleep(0);

  expect(response.status).toBe(502);
  const body = await response.json();
  expect(body.error.code).toBe("custom_no_routable_candidates");
  expect(testState.selectorRequests).toHaveLength(0);
  expect(testState.providerCalls).toHaveLength(0);
  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0].status).toBe("selector_error");
  expect(testState.ingestPayloads[0].error_code).toBe("custom_no_routable_candidates");
  const details = testState.ingestPayloads[0].decision_details as Record<string, unknown>;
  expect(details.custom_rules).toMatchObject({
    dropped_rules: [{ when: "planning", use: "openai/gone-from-catalog", thinking_level: "off" }],
    fallback_all_candidates: false,
    no_routable_rule_models: true,
  });
  expect(details.candidate_pruning).toMatchObject({
    skip_reason: "no_previous_decision",
    pruned_candidates: [],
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
  expect(testState.providerCalls).toHaveLength(0);
  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0].status).toBe("selector_error");
  expect(testState.ingestPayloads[0].error_code).toBe("custom_config_missing");
});

test(
  "streaming survives slow SLM selector and silent stream gaps longer than Bun's default idle timeout",
  async () => {
    // Regression: Bun.serve defaults idleTimeout to 10s. The SLM selector
    // blocks before the first response byte, and routed models can stay
    // silent mid-stream; both previously got the socket killed mid-request.
    // Each window is exercised by its own request, run concurrently.
    testState.selectorDelayMs = 13_000;
    testState.streamGapMsByModel = { "openai/gpt-5.5": 13_000 };
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const routerId = String(input).match(/\/internal\/routing\/routers\/([^/]+)\/resolve/)?.[1];
      if (!routerId) return originalFetch(input, init);
      if (routerId === "rtr_slow_selector") {
        return Response.json({
          organization_id: "org_1",
          api_key_id: "oak_1",
          attributed_user_id: "usr_attributed",
          enabled_models: ["openai/gpt-4.1-mini"],
          provider_keys: { openai: "sk-managed-openai" },
          provider_key_sources: { openai: "managed" },
          evals: [],
        });
      }
      return Response.json({
        organization_id: "org_1",
        api_key_id: "oak_1",
        attributed_user_id: "usr_attributed",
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
      expect(body.user_id).toBe("usr_agent");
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
    {
      Authorization: `Bearer ${runtimeRoutingToken({
        organizationId: "org_agent",
        userId: "usr_agent",
      })}`,
    },
  );

  expect(response.status).toBe(200);
  expect(testState.providerCalls).toHaveLength(2);
  expect(testState.providerCalls[0].apiKey).toBe("sk-selector");
  expect(testState.providerCalls[1]).toMatchObject({ model: "openai/gpt-4.1-mini", apiKey: "sk-agent-openai" });
  expect(testState.usageCalls).toHaveLength(0);
});

test("agent-internal runtime tokens without users remain unattributed", async () => {
  globalThis.fetch = routerFetchMock({
    resolveBodyCheck: (body) => {
      expect(body.organization_id).toBe("org_agent");
      expect(body.user_id).toBeUndefined();
      expect(body.api_key).toBeUndefined();
    },
    resolveResponse: {
      organization_id: "org_agent",
      enabled_models: ["openai/gpt-4.1-mini"],
      provider_keys: { openai: "sk-agent-openai" },
      provider_key_sources: { openai: "managed" },
    },
  });

  const response = await postChat(
    { model: "dari/routing", messages: [{ role: "user", content: "hello" }] },
    { Authorization: `Bearer ${runtimeRoutingToken({ organizationId: "org_agent" })}` },
  );

  expect(response.status).toBe(200);
  expect(testState.usageCalls).toHaveLength(0);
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
  expect(testState.providerCalls).toHaveLength(0);
  expect(testState.usageCalls).toHaveLength(0);
});

function selectOpenAIWithAnthropicFallback(): void {
  testState.selectorResponse = {
    stopReason: "stop",
    content: [
      {
        type: "text",
        text: JSON.stringify({
          selected_model: "openai/gpt-4.1-mini",
          reasoning_effort: "off",
          reason: "best fit",
          fallback_model: "anthropic/claude-sonnet-4-6",
          fallback_reasoning_effort: "medium",
          fallback_reason: "next-best model on another provider",
        }),
      },
    ],
  };
}

function fallbackRouter(overrides: Record<string, unknown>): Record<string, unknown> {
  return {
    ...routerBase,
    enabled_models: [
      "openai/gpt-4.1-mini",
      "anthropic/claude-sonnet-4-6",
    ],
    provider_keys: {
      openai: "sk-managed-openai",
      anthropic: "sk-anthropic",
    },
    provider_key_sources: { openai: "managed", anthropic: "user" },
    model_fallback_enabled: true,
    fallback_requires_different_provider: true,
    ...overrides,
  };
}
