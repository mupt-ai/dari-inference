import { CUSTOM_RULES_PROMPT, SELECTOR_SYSTEM_PROMPT } from "@mupt-ai/dari-router/policy-engine";
import { expect, test } from "bun:test";

import {
  chatPrefixEvidence,
  interactionMessageText,
  originalFetch,
  postChat,
  postResponses,
  routerBase,
  routerFetchMock,
  startServer,
  testModelConfig,
  testState,
} from "./server_test_fixture";

test("chat completions use resolved managed provider keys for selected models", async () => {
  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe("openai/gpt-4.1-mini");
  expect(response.headers.get("x-dari-provider-key-source")).toBe("managed");
  expect(response.headers.get("x-dari-lease-turns-remaining")).toBeNull();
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
  selectOpenAI();
  globalThis.fetch = routerFetchMock({
    resolveResponse: fallbackRouter({ primary_retries: 1 }),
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
          outcome: "error",
        },
        {
          model: "openai/gpt-4.1-mini",
          role: "primary",
          attempt: 2,
          outcome: "error",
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
  expect(testState.ingestPayloads[0]).toMatchObject({
    billing_terminal_outcome: "completed",
    billing_provider_attempts: [
      {
        provider: "openai",
        provider_key_source: "managed",
        role: "primary",
        attempt: 1,
        outcome: "provider_failed",
      },
      {
        provider: "openai",
        provider_key_source: "managed",
        role: "primary",
        attempt: 2,
        outcome: "provider_failed",
      },
      {
        provider: "anthropic",
        provider_key_source: "user",
        role: "fallback",
        attempt: 1,
        outcome: "completed",
      },
    ],
  });
});

test("fallback inherits a selector-granted lease", async () => {
  testState.providerSoftErrorCountByModel["openai/gpt-4.1-mini"] = 1;
  testState.dariBackend = {
    selectorModel: "lease-test-policy",
    contextWindowChars: async () => 32_000,
    negotiatedLeaseTurns: async () => [10],
    select: async (args) => ({
      decision: {
        selectedModel: "openai/gpt-4.1-mini",
        reasoningEffort: "off",
        reason: "lease the primary",
        leaseTurnsRemaining: 9,
      },
      fallbackDecision: {
        selectedModel: "anthropic/claude-sonnet-4-6",
        reasoningEffort: "medium",
        reason: "fallback",
      },
      selectorModel: args.selectorModel,
      candidates: args.candidates,
      selectorInput: args.selectorInput,
      selectorRequest: args.selectorRequest,
      outputText: "lease-test-output",
      usage: null,
      latencyMs: 1,
    }),
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: fallbackRouter({ primary_retries: 0 }),
  });

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "debug this" }],
  });
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe(
    "anthropic/claude-sonnet-4-6",
  );
  expect(response.headers.get("x-dari-lease-turns-remaining")).toBe("9");
  expect(testState.prefixStatePayloads[0].prefix_entry).toMatchObject({
    model: "anthropic/claude-sonnet-4-6",
    next_model: "anthropic/claude-sonnet-4-6",
    next_reasoning_effort: "medium",
    lease_turns_remaining: 9,
  });
});

test("retries thrown provider errors", async () => {
  testState.providerThrowOnceByModel["openai/gpt-4.1-mini"] = new Error(
    "Connection error.",
  );
  selectOpenAI();
  globalThis.fetch = routerFetchMock({
    resolveResponse: fallbackRouter({ primary_retries: 1 }),
  });

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "debug this" }],
  });

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe(
    "openai/gpt-4.1-mini",
  );
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "openai/gpt-5.6-luna",
    "openai/gpt-4.1-mini",
    "openai/gpt-4.1-mini",
  ]);
  expect(testState.ingestPayloads[0]).toMatchObject({
    status: "completed",
    selected_model: "openai/gpt-4.1-mini",
    decision_details: {
      provider_attempts: [
        {
          model: "openai/gpt-4.1-mini",
          role: "primary",
          attempt: 1,
          outcome: "error",
        },
        {
          model: "openai/gpt-4.1-mini",
          role: "primary",
          attempt: 2,
          outcome: "completed",
        },
      ],
    },
  });
});

test("retries a stream that fails before producing output", async () => {
  let streamAttempt = 0;
  let failedStreamClosed = false;
  testState.streamEvents = () => ({
    async *[Symbol.asyncIterator]() {
      streamAttempt += 1;
      if (streamAttempt === 1) {
        try {
          yield {
            type: "error",
            error: {
              stopReason: "error",
              errorMessage: "Connection error.",
              content: [],
            },
          };
          await new Promise(() => {});
        } finally {
          failedStreamClosed = true;
        }
        return;
      }
      yield { type: "text_delta", contentIndex: 0, delta: "hello" };
      yield {
        type: "done",
        message: {
          stopReason: "stop",
          usage: { input: 4, output: 2, totalTokens: 6 },
        },
      };
    },
  });
  selectOpenAI();
  globalThis.fetch = routerFetchMock({
    resolveResponse: fallbackRouter({ primary_retries: 1 }),
  });

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "debug this" }],
    stream: true,
  });
  const body = await response.text();

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe(
    "openai/gpt-4.1-mini",
  );
  expect(body).toContain('"delta":{"content":"hello"}');
  expect(body).not.toContain("provider_execution_failed");
  expect(failedStreamClosed).toBe(true);
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "openai/gpt-5.6-luna",
    "openai/gpt-4.1-mini",
    "openai/gpt-4.1-mini",
  ]);
  expect(testState.ingestPayloads[0]).toMatchObject({
    status: "completed",
    selected_model: "openai/gpt-4.1-mini",
    decision_details: {
      provider_attempts: [
        {
          model: "openai/gpt-4.1-mini",
          role: "primary",
          attempt: 1,
          outcome: "error",
        },
        {
          model: "openai/gpt-4.1-mini",
          role: "primary",
          attempt: 2,
          outcome: "completed",
        },
      ],
    },
  });
});

test("retries a stream when its provider WebSocket closes after the start event", async () => {
  let streamAttempt = 0;
  let failedStreamClosed = false;
  testState.streamEvents = () => ({
    async *[Symbol.asyncIterator]() {
      streamAttempt += 1;
      if (streamAttempt === 1) {
        try {
          yield { type: "start", partial: { stopReason: "stop", content: [] } };
          throw new Error("WebSocket closed 1006 Connection ended");
        } finally {
          failedStreamClosed = true;
        }
      }
      yield { type: "start", partial: { stopReason: "stop", content: [] } };
      yield { type: "text_delta", contentIndex: 0, delta: "hello" };
      yield {
        type: "done",
        message: {
          stopReason: "stop",
          content: [{ type: "text", text: "hello" }],
          usage: { input: 4, output: 2, totalTokens: 6 },
        },
      };
    },
  });
  selectOpenAI();
  globalThis.fetch = routerFetchMock({
    resolveResponse: fallbackRouter({ primary_retries: 1 }),
  });

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "debug this" }],
    stream: true,
  });
  const body = await response.text();

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe(
    "openai/gpt-4.1-mini",
  );
  expect(body).toContain('"delta":{"content":"hello"}');
  expect(body).not.toContain("Provider request failed");
  expect(failedStreamClosed).toBe(true);
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "openai/gpt-5.6-luna",
    "openai/gpt-4.1-mini",
    "openai/gpt-4.1-mini",
  ]);
  expect(testState.ingestPayloads[0]).toMatchObject({
    status: "completed",
    selected_model: "openai/gpt-4.1-mini",
    decision_details: {
      provider_attempts: [
        {
          model: "openai/gpt-4.1-mini",
          role: "primary",
          attempt: 1,
          outcome: "error",
        },
        {
          model: "openai/gpt-4.1-mini",
          role: "primary",
          attempt: 2,
          outcome: "completed",
        },
      ],
    },
  });
});

test.each([
  {
    name: "flat error event",
    failedEvent: { type: "error", errorMessage: "Connection error." },
  },
  {
    name: "terminal error message",
    failedEvent: {
      type: "done",
      message: {
        stopReason: "error",
        errorMessage: "Connection error.",
        content: [],
      },
    },
  },
])("retries a stream whose first meaningful event is a $name", async ({ failedEvent }) => {
  let streamAttempt = 0;
  testState.streamEvents = () =>
    (async function* () {
      streamAttempt += 1;
      yield { type: "start", partial: { stopReason: "stop", content: [] } };
      if (streamAttempt === 1) {
        yield failedEvent;
        return;
      }
      yield { type: "text_delta", contentIndex: 0, delta: "hello" };
      yield {
        type: "done",
        message: {
          stopReason: "stop",
          content: [{ type: "text", text: "hello" }],
          usage: { input: 4, output: 2, totalTokens: 6 },
        },
      };
    })();
  selectOpenAI();
  globalThis.fetch = routerFetchMock({
    resolveResponse: fallbackRouter({ primary_retries: 1 }),
  });

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "debug this" }],
    stream: true,
  });
  const body = await response.text();

  expect(response.status).toBe(200);
  expect(body).toContain('"delta":{"content":"hello"}');
  expect(body).not.toContain("Provider request failed");
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "openai/gpt-5.6-luna",
    "openai/gpt-4.1-mini",
    "openai/gpt-4.1-mini",
  ]);
  expect(testState.ingestPayloads[0]).toMatchObject({
    status: "completed",
    decision_details: {
      provider_attempts: [
        { role: "primary", attempt: 1, outcome: "error" },
        { role: "primary", attempt: 2, outcome: "completed" },
      ],
    },
  });
});

test("omitted fallback setting keeps fallback enabled", async () => {
  testState.providerSoftErrorCountByModel["openai/gpt-4.1-mini"] = 1;
  selectOpenAI();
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

test("prompt policy rejections skip identical retries and use the fallback", async () => {
  testState.providerSoftErrorMessageOnceByModel["openai/gpt-4.1-mini"] =
    "Codex error: Invalid prompt: your prompt was flagged as potentially violating our usage policy.";
  selectOpenAI();
  globalThis.fetch = routerFetchMock({
    resolveResponse: fallbackRouter({ primary_retries: 2 }),
  });

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "continue the coding session" }],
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

test("stream metadata before a prompt policy rejection still falls back", async () => {
  testState.streamEvents = (model) => ({
    async *[Symbol.asyncIterator]() {
      if (model === "openai/gpt-4.1-mini") {
        yield {
          type: "provider_event",
          event: { type: "response.created", response: { id: "resp_rejected" } },
        };
        yield {
          type: "error",
          error: {
            stopReason: "error",
            errorMessage:
              "Codex error: Invalid prompt: your prompt was flagged as potentially violating our usage policy.",
            content: [],
          },
        };
        return;
      }
      yield { type: "text_delta", contentIndex: 0, delta: "fallback worked" };
      yield {
        type: "done",
        message: { stopReason: "stop", usage: { input: 4, output: 2, totalTokens: 6 } },
      };
    },
  });
  selectOpenAI();
  globalThis.fetch = routerFetchMock({
    resolveResponse: fallbackRouter({ primary_retries: 2 }),
  });

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "continue the coding session" }],
    stream: true,
  });
  const body = await response.text();

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe(
    "anthropic/claude-sonnet-4-6",
  );
  expect(body).toContain("fallback worked");
  expect(body).not.toContain("Invalid prompt");
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "openai/gpt-5.6-luna",
    "openai/gpt-4.1-mini",
    "anthropic/claude-sonnet-4-6",
  ]);
});

test("server-tool execution commits the stream before a later failure", async () => {
  testState.streamEvents = (model) => ({
    async *[Symbol.asyncIterator]() {
      if (model === "anthropic/claude-sonnet-4-6") {
        yield {
          type: "server_tool_call_start",
          contentIndex: 0,
          serverToolCall: {
            id: "srvtool_1",
            name: "tool_search_tool",
            arguments: { query: "read" },
          },
        };
        yield {
          type: "error",
          error: {
            stopReason: "error",
            errorMessage: "provider failed after server tool execution",
            content: [],
          },
        };
        return;
      }
      yield { type: "text_delta", contentIndex: 0, delta: "must not run" };
      yield { type: "done", message: { stopReason: "stop", content: [] } };
    },
  });
  selectAnthropic();
  globalThis.fetch = routerFetchMock({
    resolveResponse: fallbackRouter({ primary_retries: 0 }),
  });

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "continue the coding session" }],
    stream: true,
  });
  const body = await response.text();

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe(
    "anthropic/claude-sonnet-4-6",
  );
  expect(body).toContain("provider failed after server tool execution");
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "openai/gpt-5.6-luna",
    "anthropic/claude-sonnet-4-6",
  ]);
});

test("retries ordinary primary failures before fallback", async () => {
  selectOpenAI();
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
    "openai/gpt-4.1-mini",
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
          outcome: "error",
        },
        {
          model: "openai/gpt-4.1-mini",
          role: "primary",
          attempt: 2,
          outcome: "error",
        },
        {
          model: "openai/gpt-4.1-mini",
          role: "primary",
          attempt: 3,
          outcome: "error",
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

test("retries stream setup failures despite their error details", async () => {
  testState.providerThrowOnceByModel["openai/gpt-4.1-mini"] = new Error(
    "401 invalid API key",
  );
  selectOpenAI();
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
    "openai/gpt-4.1-mini",
  );
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "openai/gpt-5.6-luna",
    "openai/gpt-4.1-mini",
    "openai/gpt-4.1-mini",
  ]);
  expect(testState.ingestPayloads[0]).toMatchObject({
    status: "completed",
    selected_model: "openai/gpt-4.1-mini",
    decision_details: {
      provider_attempts: [
        {
          model: "openai/gpt-4.1-mini",
          role: "primary",
          attempt: 1,
          outcome: "error",
        },
        {
          model: "openai/gpt-4.1-mini",
          role: "primary",
          attempt: 2,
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
  selectOpenAI();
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
          outcome: "error",
        },
        {
          model: "anthropic/claude-sonnet-4-6",
          role: "fallback",
          attempt: 1,
          outcome: "error",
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
  const selectorPayload = JSON.parse(interactionMessageText(testState.selectorRequests[0], 1));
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
          rank: 3,
          rank_total: 3,
          z_score: -1.41,
          notes: "fast",
        },
        {
          model_id: "anthropic/claude-sonnet-4-6",
          thinking_level: "medium",
          score: 81,
          rank: 1,
          rank_total: 3,
          z_score: 0.71,
          notes: null,
        },
        {
          model_id: "anthropic/claude-sonnet-4-6",
          thinking_level: "high",
          score: 81,
          rank: 1,
          rank_total: 3,
          z_score: 0.71,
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
          selected_model: "deepseek-ai/DeepSeek-V4-Pro-0813",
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
      enabled_models: ["openai/gpt-4.1-mini", "deepseek-ai/DeepSeek-V4-Pro-0813"],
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
  const selectorPayload = JSON.parse(interactionMessageText(testState.selectorRequests[0], 1));
  expect(selectorPayload.candidate_pairs).toEqual([
    { model: "deepseek-ai/DeepSeek-V4-Pro-0813", thinking_level: "high" },
  ]);
  expect(testState.providerCalls[1]).toMatchObject({
    model: "deepseek-ai/DeepSeek-V4-Pro-0813",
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
      enabled_models: ["openai/gpt-4.1-mini", "deepseek-ai/DeepSeek-V4-Pro-0813"],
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

  await Bun.sleep(0);

  expect(response.status).toBe(200);
  const selectorPayload = JSON.parse(interactionMessageText(testState.selectorRequests[0], 1));
  expect(selectorPayload.candidate_pairs).toEqual([
    { model: "openai/gpt-4.1-mini", thinking_level: "off" },
  ]);
  expect(testState.providerCalls[1]).toMatchObject({ model: "openai/gpt-4.1-mini", apiKey: "sk-managed-openai" });
  const details = testState.ingestPayloads[0].decision_details as Record<string, unknown>;
  expect(details.candidate_pruning).toMatchObject({
    capability_pruned_models: [
      { model: "deepseek-ai/DeepSeek-V4-Pro-0813", reason: "image_input_unsupported" },
    ],
  });
});

test("disabling image capability filtering keeps text-only candidates for image requests", async () => {
  testState.selectorResponse = {
    stopReason: "stop",
    content: [
      {
        type: "text",
        text: JSON.stringify({ selected_model: "deepseek-ai/DeepSeek-V4-Pro-0813", reasoning_effort: "high", reason: "cheapest available" }),
      },
    ],
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: ["openai/gpt-4.1-mini", "deepseek-ai/DeepSeek-V4-Pro-0813"],
      provider_keys: { openai: "sk-managed-openai", fireworks: "sk-fireworks" },
      provider_key_sources: { openai: "managed", fireworks: "user" },
      image_capability_filtering: false,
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
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  const selectorPayload = JSON.parse(interactionMessageText(testState.selectorRequests[0], 1));
  const offeredModels = new Set(
    (selectorPayload.candidate_pairs as Array<{ model: string }>).map((pair) => pair.model),
  );
  expect(offeredModels).toEqual(new Set([
    "openai/gpt-4.1-mini",
    "deepseek-ai/DeepSeek-V4-Pro-0813",
  ]));
  expect(testState.providerCalls[1]).toMatchObject({
    model: "deepseek-ai/DeepSeek-V4-Pro-0813",
    apiKey: "sk-fireworks",
  });
  const details = testState.ingestPayloads[0].decision_details as Record<string, unknown>;
  expect(details.candidate_pruning).not.toHaveProperty("capability_pruned_models");
});

test("disabling image capability filtering lets image requests reach text-only-model routers", async () => {
  testState.selectorResponse = {
    stopReason: "stop",
    content: [
      {
        type: "text",
        text: JSON.stringify({ selected_model: "deepseek-ai/DeepSeek-V4-Pro-0813", reasoning_effort: "high", reason: "only model" }),
      },
    ],
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: ["deepseek-ai/DeepSeek-V4-Pro-0813"],
      provider_keys: { fireworks: "sk-fireworks" },
      provider_key_sources: { fireworks: "user" },
      image_capability_filtering: false,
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

  expect(response.status).toBe(200);
  expect(testState.providerCalls[1]).toMatchObject({
    model: "deepseek-ai/DeepSeek-V4-Pro-0813",
    apiKey: "sk-fireworks",
  });
});

test("rejects image requests when no enabled model accepts image input", async () => {
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: ["deepseek-ai/DeepSeek-V4-Pro-0813"],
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
    error: { code: "no_image_capable_candidates" },
  });
  expect(testState.providerCalls).toHaveLength(0);
  expect(testState.selectorRequests).toHaveLength(0);
});

test("offers Anthropic and OpenAI structured-output candidates to the selector", async () => {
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
  const selectorPayload = JSON.parse(interactionMessageText(testState.selectorRequests[0], 1));
  expect(selectorPayload.candidate_pairs).toEqual([
    { model: "anthropic/claude-sonnet-4-6", thinking_level: "medium" },
    { model: "anthropic/claude-sonnet-4-6", thinking_level: "high" },
    { model: "openai/gpt-4.1-mini", thinking_level: "off" },
  ]);
  expect(testState.providerCalls[1]).toMatchObject({ model: "openai/gpt-4.1-mini" });
});

test("routes structured output to Anthropic when it is the only enabled provider", async () => {
  testState.selectorResponse = {
    stopReason: "stop",
    content: [{
      type: "text",
      text: JSON.stringify({
        selected_model: "anthropic/claude-sonnet-4-6",
        reasoning_effort: "medium",
        reason: "supports structured output",
      }),
    }],
  };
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

  expect(response.status).toBe(200);
  expect(testState.providerCalls.at(-1)).toMatchObject({
    model: "anthropic/claude-sonnet-4-6",
    selectedReasoningEffort: "medium",
  });
});

test("drops previous decision when reasoning filter removes its model", async () => {
  const turn2 = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "use deep reasoning" },
    ],
    reasoning_effort: "high" as const,
  };
  const { chain, fingerprints: fps } = chatPrefixEvidence(turn2);
  testState.selectorResponse = {
    stopReason: "stop",
    content: [
      {
        type: "text",
        text: JSON.stringify({
          selected_model: "deepseek-ai/DeepSeek-V4-Pro-0813",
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
      enabled_models: ["openai/gpt-4.1-mini", "deepseek-ai/DeepSeek-V4-Pro-0813"],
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
  const selectorPayload = JSON.parse(interactionMessageText(testState.selectorRequests[0], 1));
  expect(selectorPayload.candidate_pairs).toEqual([
    { model: "deepseek-ai/DeepSeek-V4-Pro-0813", thinking_level: "high" },
  ]);
  expect(selectorPayload.previous_decision).toBeNull();
  expect(testState.providerCalls[1]).toMatchObject({
    model: "deepseek-ai/DeepSeek-V4-Pro-0813",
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

test("catalog prices without cached rates bill cache buckets at input rate", async () => {
  const model = "fireworks/acme/custom-model";
  const turn2 = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "next question" },
    ],
  };
  const { chain, fingerprints: fps } = chatPrefixEvidence(turn2);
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
  const selectorPayload = JSON.parse(interactionMessageText(testState.selectorRequests[0], 1));
  const estimate = selectorPayload.cost_estimates[0] as Record<string, number>;
  expect(estimate.warm_tokens).toBe(2000);
  expect(estimate.est_input_cost_usd).toBeCloseTo(
    (estimate.est_prompt_tokens * 2) / 1_000_000,
    12
  );
});

test("catalog cached rates flow into estimates and provider pricing alike", async () => {
  const model = "fireworks/deepseek-ai/DeepSeek-V4-Flash";
  const turn2 = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "next question" },
    ],
  };
  const { chain, fingerprints: fps } = chatPrefixEvidence(turn2);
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
  const selectorPayload = JSON.parse(interactionMessageText(testState.selectorRequests[0], 1));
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
  const selectorPayload = JSON.parse(interactionMessageText(testState.selectorRequests[0], 1));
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
  // The shared selector prompt with the rules addendum.
  const systemPrompt = interactionMessageText(testState.selectorRequests[0], 0);
  expect(systemPrompt).toBe(`${SELECTOR_SYSTEM_PROMPT}\n\n${CUSTOM_RULES_PROMPT}`);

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

test("custom routers select through the same selector chain as every router", async () => {
  let seen: { customRules: unknown; candidates: unknown } | undefined;
  testState.dariBackend = {
    selectorModel: "chain-policy",
    contextWindowChars: async () => 32_000,
    select: async (args) => {
      seen = {
        customRules: (args.selectorInput as Record<string, unknown>).custom_rules,
        candidates: args.candidates,
      };
      return {
        decision: { selectedModel: "openai/gpt-5.5", reasoningEffort: "high", reason: "planning" },
        selectorModel: args.selectorModel,
        candidates: args.candidates,
        selectorInput: args.selectorInput,
        selectorRequest: args.selectorRequest,
        outputText: "chain-output",
        usage: null,
        latencyMs: 1,
      };
    },
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: ["openai/gpt-4.1-mini", "openai/gpt-5.5"],
      provider_keys: { openai: "sk-managed-openai" },
      provider_key_sources: { openai: "managed" },
      routing_strategy: "custom",
      custom_config: {
        rules: [{ when: "planning", use: "openai/gpt-5.5", thinking_level: "high" }],
        default: "openai/gpt-4.1-mini",
        default_thinking_level: "off",
      },
      model_prices: {
        "openai/gpt-5.5": { input: 5, output: 30 },
        "openai/gpt-4.1-mini": { input: 0.4, output: 1.6 },
      },
      evals: [],
    },
  });

  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "plan it" }] });
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe("openai/gpt-5.5");
  expect(testState.selectorRequests).toHaveLength(0);
  expect(seen?.customRules).toEqual([
    { when: "planning", use: "openai/gpt-5.5", thinking_level: "high" },
  ]);
  expect(seen?.candidates).toEqual([
    { model: "openai/gpt-5.5", reasoningEffort: "high" },
    { model: "openai/gpt-4.1-mini", reasoningEffort: "off" },
  ]);
  expect(testState.ingestPayloads[0].selector).toMatchObject({ selector_model: "chain-policy" });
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
  const selectorPayload = JSON.parse(interactionMessageText(testState.selectorRequests[0], 1));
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

test("image capability exclusions are audited even without a core pruning audit", async () => {
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      enabled_models: ["openai/gpt-4.1-mini", "deepseek-ai/DeepSeek-V4-Pro-0813"],
      provider_keys: { openai: "sk-managed-openai", fireworks: "sk-fireworks" },
      provider_key_sources: { openai: "managed", fireworks: "user" },
      routing_strategy: "custom",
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
  await Bun.sleep(0);

  // The missing custom config still fails the request, but the capability
  // exclusions that already ran are preserved in the logged audit.
  expect(response.status).toBe(502);
  expect((await response.json()).error.code).toBe("custom_config_missing");
  const details = testState.ingestPayloads[0].decision_details as Record<string, unknown>;
  expect(details.candidate_pruning).toEqual({
    capability_pruned_models: [
      { model: "deepseek-ai/DeepSeek-V4-Pro-0813", reason: "image_input_unsupported" },
    ],
  });
});

test(
  "streaming survives slow Dari selector and silent stream gaps longer than Bun's default idle timeout",
  async () => {
    // Regression: Bun.serve defaults idleTimeout to 10s. The Dari selector
    // blocks before the first response byte, and routed models can stay
    // silent mid-stream; both previously got the socket killed mid-request.
    // The two paths run concurrently, and the stream-gap path crosses both
    // the slow-selector and silent-provider windows.
    testState.selectorDelayMs = 13_000;
    testState.streamGapMsByModel = { "openai/gpt-4.1-mini": 13_000 };
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const routerId = String(input).match(/\/internal\/routing\/routers\/([^/]+)\/resolve/)?.[1];
      if (!routerId) return originalFetch(input, init);
      if (routerId === "rtr_slow_selector") {
        return Response.json({
          router_id: routerId,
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
        router_id: routerId,
        organization_id: "org_1",
        api_key_id: "oak_1",
        attributed_user_id: "usr_attributed",
        enabled_models: ["openai/gpt-4.1-mini"],
        provider_keys: { openai: "sk-managed-openai" },
        provider_key_sources: { openai: "managed" },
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
      expect(elapsedMs).toBeLessThan(32_000);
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

function selectAnthropic(): void {
  testState.selectorResponse = {
    stopReason: "stop",
    content: [
      {
        type: "text",
        text: JSON.stringify({
          selected_model: "anthropic/claude-sonnet-4-6",
          reasoning_effort: "medium",
          reason: "best fit",
        }),
      },
    ],
  };
}

function selectOpenAI(): void {
  testState.selectorResponse = {
    stopReason: "stop",
    content: [
      {
        type: "text",
        text: JSON.stringify({
          selected_model: "openai/gpt-4.1-mini",
          reasoning_effort: "off",
          reason: "best fit",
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

test("Jev eval relevance filters the router's cards plus the public catalog and records the verdicts", async () => {
  const seenEvals: unknown[] = [];
  testState.dariBackend = {
    selectorModel: "relevance-test-policy",
    contextWindowChars: async () => 32_000,
    evalRelevance: {
      apiKey: "ts-key",
      endpoint: "https://api.typesafe.ai/v1",
      model: "jev-latest",
      timeoutMs: 5_000,
    },
    select: async (args) => {
      seenEvals.push(args.selectorInput.imported_evals.map((card) => card.id));
      return {
        decision: {
          selectedModel: "openai/gpt-4.1-mini",
          reasoningEffort: "off",
          reason: "relevance test",
        },
        selectorModel: args.selectorModel,
        candidates: args.candidates,
        selectorInput: args.selectorInput,
        selectorRequest: args.selectorRequest,
        outputText: "relevance-test-output",
        usage: null,
        latencyMs: 1,
      };
    },
  };
  testState.jevResponse = (body) => ({
    model: "jev-1.13.0",
    answers: Object.fromEntries(
      Object.keys(body.questions).map((id) => [
        id,
        { type: "noul", noul: id === "evl_public_legal" ? 0.91 : 0.07 },
      ]),
    ),
    usage: { input_tokens: 800, output_tokens: 44 },
  });
  const score = (model: string) => ({ model_id: model, score: 50, notes: null, thinking_level: null });
  globalThis.fetch = routerFetchMock({
    resolveBodyCheck: (body) => {
      expect(body.include_public_eval_catalog).toBe(true);
    },
    resolveResponse: fallbackRouter({
      evals: [
        {
          id: "evl_router_swe",
          name: "SWE-bench Verified",
          description: "Fixes real software issues.",
          min_score: 0,
          max_score: 100,
          scores: [score("openai/gpt-4.1-mini"), score("anthropic/claude-sonnet-4-6")],
        },
      ],
      public_eval_catalog: [
        {
          id: "evl_public_legal",
          name: "LegalBench",
          description: "Legal reasoning.",
          min_score: 0,
          max_score: 100,
          source_id: "vals_ai",
          source_name: "Vals AI",
          source_url: "https://example.invalid/legal",
          harness: "leaderboard",
          updated_at: "2026-09-01T00:00:00Z",
          scores: [score("openai/gpt-4.1-mini"), score("anthropic/claude-sonnet-4-6")],
        },
      ],
    }),
  });

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "Summarize the indemnity clause in this contract." }],
  });
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(testState.jevRequests).toHaveLength(1);
  expect(Object.keys(testState.jevRequests[0]!.questions)).toEqual([
    "evl_router_swe",
    "evl_public_legal",
  ]);
  expect(seenEvals).toEqual([["evl_public_legal"]]);
  expect(testState.ingestPayloads[0].decision_details).toMatchObject({
    eval_relevance: {
      model: "jev-1.13.0",
      cards: [
        { id: "evl_router_swe", relevance: 0.07, kept: false },
        { id: "evl_public_legal", relevance: 0.91, kept: true },
      ],
      usage: { input_tokens: 800, output_tokens: 44 },
    },
  });
  const selector = testState.ingestPayloads[0].selector as { evals: Array<{ id: string }> };
  expect(selector.evals.map((card) => card.id)).toEqual(["evl_public_legal"]);
});
