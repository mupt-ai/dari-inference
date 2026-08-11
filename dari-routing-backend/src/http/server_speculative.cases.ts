import { optionsFingerprints, prefixChain, type ChatCompletionRequest } from "@mupt-ai/dari-router/policy-engine";
import { expect, test } from "bun:test";

import { interactionPrefixChain } from "../context/interaction_fingerprint";
import { openAIResponsesToInteraction } from "../protocol/input/openai_responses";
import type { ProviderIdentity } from "../interaction/types";
import {
  DEFAULT_SELECTOR_MODEL,
  postChat,
  postResponses,
  routerBase,
  routerFetchMock,
  testState,
} from "./server_test_fixture";

const OPENAI_TARGET: ProviderIdentity = {
  provider: "openai",
  api: "openai-responses",
  model: "gpt-4.1-mini",
};

test("custom routers start the previous model while the selector runs", async () => {
  let releaseSelector: () => void = () => {};
  testState.selectorGate = new Promise<void>((resolve) => {
    releaseSelector = resolve;
  });
  const payload = chatTurn();
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      routing_strategy: "custom",
      custom_config: { rules: [{ when: "all requests", use: "openai/gpt-4.1-mini", thinking_level: "off" }] },
      speculative_routing: true,
      prefix_hits: [chatPrefixEntry(payload, { conversation_id: "c-speculative" })],
    },
  });

  const responsePromise = postChat(payload);
  await Bun.sleep(0);
  expect(testState.providerCalls).toHaveLength(2);
  expect(testState.providerCalls[0]).toMatchObject({
    model: "openai/gpt-4.1-mini",
    sessionId: "c-speculative",
  });
  expect(testState.providerCalls[1]).toMatchObject({
    model: DEFAULT_SELECTOR_MODEL,
    apiKey: "sk-selector",
  });

  releaseSelector();
  const response = await responsePromise;
  expect(response.status).toBe(200);
  expect(testState.providerCalls).toHaveLength(2);
});

test("speculative non-streaming serves the incumbent and persists the next decision", async () => {
  const payload = chatTurn("harder follow-up");
  selectAnthropic();
  globalThis.fetch = routerFetchMock({
    resolveResponse: twoModelRouter({
      routing_strategy: "custom",
      custom_config: {
        rules: [
          { when: "simple", use: "openai/gpt-4.1-mini", thinking_level: "off" },
          { when: "hard", use: "anthropic/claude-sonnet-4-6", thinking_level: "medium" },
        ],
      },
      speculative_routing: true,
      prefix_hits: [chatPrefixEntry(payload, { conversation_id: "c-switch" })],
    }),
  });

  const response = await postChat(payload);
  expect(response.status).toBe(200);
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "openai/gpt-4.1-mini",
    DEFAULT_SELECTOR_MODEL,
  ]);
  expect(response.headers.get("x-dari-selected-model")).toBe("openai/gpt-4.1-mini");
  expect(testState.usageCalls).toHaveLength(1);
  expect(testState.usageCalls[0].body.model).toBe("openai/gpt-4.1-mini");
  expect(testState.ingestPayloads[0].prefix_entry).toMatchObject({
    model: "openai/gpt-4.1-mini",
    reasoning_bucket: "off",
    next_model: "anthropic/claude-sonnet-4-6",
    next_reasoning_effort: "medium",
  });
});

test("speculative Chat streaming serves the incumbent and persists the next model before EOF", async () => {
  let releaseSelector: () => void = () => {};
  testState.selectorGate = new Promise<void>((resolve) => {
    releaseSelector = resolve;
  });
  testState.streamEvents = successfulStream;
  selectAnthropic();
  const payload = { ...chatTurn("harder follow-up"), stream: true };
  globalThis.fetch = routerFetchMock({
    resolveResponse: twoModelRouter({
      routing_strategy: "custom",
      custom_config: {
        rules: [
          { when: "simple", use: "openai/gpt-4.1-mini", thinking_level: "off" },
          { when: "hard", use: "anthropic/claude-sonnet-4-6", thinking_level: "medium" },
        ],
      },
      speculative_routing: true,
      prefix_hits: [chatPrefixEntry(payload, { conversation_id: "c-chat-stream" })],
    }),
  });

  const response = await postChat(payload);
  expect(response.headers.get("x-dari-selected-model")).toBe("openai/gpt-4.1-mini");
  const reader = response.body!.getReader();
  const decoder = new TextDecoder();
  let text = "";
  while (!text.includes('"content":"hel"')) {
    const chunk = await reader.read();
    expect(chunk.done).toBe(false);
    text += decoder.decode(chunk.value, { stream: true });
  }
  let finished = false;
  const readRest = (async () => {
    while (true) {
      const chunk = await reader.read();
      if (chunk.done) break;
      text += decoder.decode(chunk.value, { stream: true });
    }
    finished = true;
  })();
  await Bun.sleep(0);
  expect(finished).toBe(false);
  expect(testState.ingestPayloads).toHaveLength(0);

  releaseSelector();
  await readRest;
  expect(text).toContain("data: [DONE]");
  expect(testState.ingestPayloads).toHaveLength(1);
  const reportedPrefix = testState.ingestPayloads[0].prefix_entry as Record<string, unknown>;
  expect(reportedPrefix).toMatchObject({
    model: "openai/gpt-4.1-mini",
    reasoning_bucket: "off",
    next_model: "anthropic/claude-sonnet-4-6",
    next_reasoning_effort: "medium",
  });

  testState.providerCalls = [];
  testState.ingestPayloads = [];
  testState.selectorRequests = [];
  testState.selectorGate = null;
  const nextPayload = {
    ...payload,
    messages: [
      ...(payload.messages ?? []),
      { role: "assistant", content: "hello" },
      { role: "user", content: "one more follow-up" },
    ],
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: twoModelRouter({
      routing_strategy: "custom",
      custom_config: {
        rules: [
          { when: "simple", use: "openai/gpt-4.1-mini", thinking_level: "off" },
          { when: "hard", use: "anthropic/claude-sonnet-4-6", thinking_level: "medium" },
        ],
      },
      speculative_routing: true,
      prefix_hits: [
        {
          ...reportedPrefix,
          hash: reportedPrefix.prefix_hash,
          updated_at: new Date().toISOString(),
        },
      ],
    }),
  });

  const nextResponse = await postChat(nextPayload);
  await nextResponse.text();
  expect(nextResponse.headers.get("x-dari-selected-model")).toBe("anthropic/claude-sonnet-4-6");
  expect(testState.providerCalls[0].model).toBe("anthropic/claude-sonnet-4-6");
});

test("speculative Responses streaming holds response.completed until next_model is persisted", async () => {
  let releaseSelector: () => void = () => {};
  testState.selectorGate = new Promise<void>((resolve) => {
    releaseSelector = resolve;
  });
  testState.streamEvents = successfulStream;
  selectAnthropic();
  const payload = responsesTurn();
  globalThis.fetch = routerFetchMock({
    resolveResponse: twoModelRouter({
      routing_strategy: "custom",
      custom_config: {
        rules: [
          { when: "simple", use: "openai/gpt-4.1-mini", thinking_level: "off" },
          { when: "hard", use: "anthropic/claude-sonnet-4-6", thinking_level: "medium" },
        ],
      },
      speculative_routing: true,
      prefix_hits: [responsesPrefixEntry(payload, { conversation_id: "c-responses-stream" })],
    }),
  });

  const response = await postResponses(payload);
  expect(response.headers.get("x-dari-selected-model")).toBe("openai/gpt-4.1-mini");
  const reader = response.body!.getReader();
  const decoder = new TextDecoder();
  let text = "";
  while (!text.includes("response.output_text.delta")) {
    const chunk = await reader.read();
    expect(chunk.done).toBe(false);
    text += decoder.decode(chunk.value, { stream: true });
  }
  let finished = false;
  const readRest = (async () => {
    while (true) {
      const chunk = await reader.read();
      if (chunk.done) break;
      text += decoder.decode(chunk.value, { stream: true });
    }
    finished = true;
  })();
  await Bun.sleep(0);
  expect(finished).toBe(false);
  expect(text).not.toContain("response.completed");
  expect(testState.ingestPayloads).toHaveLength(0);

  releaseSelector();
  await readRest;
  expect(text).toContain("response.completed");
  expect(testState.ingestPayloads[0].prefix_entry).toMatchObject({
    model: "openai/gpt-4.1-mini",
    reasoning_bucket: "off",
    next_model: "anthropic/claude-sonnet-4-6",
    next_reasoning_effort: "medium",
  });
  expect(testState.providerCalls[0]).toMatchObject({
    model: "openai/gpt-4.1-mini",
    sessionId: "codex-thread-speculative",
  });
});

test("disabling speculative routing keeps selector-first execution", async () => {
  const payload = chatTurn();
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      routing_strategy: "custom",
      custom_config: { rules: [{ when: "all requests", use: "openai/gpt-4.1-mini", thinking_level: "off" }] },
      speculative_routing: false,
      prefix_hits: [chatPrefixEntry(payload, { conversation_id: "c-disabled" })],
    },
  });

  const response = await postChat(payload);
  expect(response.status).toBe(200);
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    DEFAULT_SELECTOR_MODEL,
    "openai/gpt-4.1-mini",
  ]);
});

test("a failed speculative provider attempt is retried after selection", async () => {
  const payload = chatTurn();
  testState.providerThrowOnceByModel["openai/gpt-4.1-mini"] = new Error("transient failure");
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      routing_strategy: "custom",
      custom_config: { rules: [{ when: "all requests", use: "openai/gpt-4.1-mini", thinking_level: "off" }] },
      speculative_routing: true,
      prefix_hits: [chatPrefixEntry(payload, { conversation_id: "c-retry" })],
    },
  });

  const response = await postChat(payload);
  expect(response.status).toBe(200);
  expect(testState.providerCalls.filter((call) => call.model === "openai/gpt-4.1-mini")).toHaveLength(2);
  expect(testState.providerCalls.filter((call) => call.model === DEFAULT_SELECTOR_MODEL)).toHaveLength(1);
});

test("a soft-error speculative result is retried after selection", async () => {
  const payload = chatTurn();
  testState.providerSoftErrorOnceByModel.add("openai/gpt-4.1-mini");
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      routing_strategy: "custom",
      custom_config: { rules: [{ when: "all requests", use: "openai/gpt-4.1-mini", thinking_level: "off" }] },
      speculative_routing: true,
      prefix_hits: [chatPrefixEntry(payload, { conversation_id: "c-soft-retry" })],
    },
  });

  const response = await postChat(payload);
  expect(response.status).toBe(200);
  expect(testState.providerCalls.filter((call) => call.model === "openai/gpt-4.1-mini")).toHaveLength(2);
  expect(testState.providerCalls.filter((call) => call.model === DEFAULT_SELECTOR_MODEL)).toHaveLength(1);
});

test("speculative recovery uses the selected route when the derived fallback is the failed incumbent", async () => {
  const payload = chatTurn();
  testState.providerSoftErrorCountByModel["openai/gpt-4.1-mini"] = 1;
  testState.selectorResponse = {
    stopReason: "stop",
    content: [
      {
        type: "text",
        text: JSON.stringify({
          selected_model: "fireworks/deepseek-ai/DeepSeek-V4-Pro",
          reasoning_effort: "high",
          reason: "best current route",
        }),
      },
    ],
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: [
        "openai/gpt-4.1-mini",
        "fireworks/deepseek-ai/DeepSeek-V4-Pro",
        "anthropic/claude-sonnet-4-6",
      ],
      provider_keys: {
        openai: "sk-managed-openai",
        fireworks: "sk-managed-fireworks",
        anthropic: "sk-managed-anthropic",
      },
      provider_key_sources: {
        openai: "managed",
        fireworks: "managed",
        anthropic: "managed",
      },
      routing_strategy: "custom",
      custom_config: {
        rules: [
          { when: "simple", use: "openai/gpt-4.1-mini", thinking_level: "off" },
          {
            when: "complex",
            use: "fireworks/deepseek-ai/DeepSeek-V4-Pro",
            thinking_level: "high",
          },
          {
            when: "fallback",
            use: "anthropic/claude-sonnet-4-6",
            thinking_level: "medium",
          },
        ],
      },
      primary_retries: 0,
      model_fallback_enabled: true,
      fallback_requires_different_provider: true,
      speculative_routing: true,
      prefix_hits: [chatPrefixEntry(payload, { conversation_id: "c-ranked-fallback" })],
      evals: [],
    },
  });

  const response = await postChat(payload);
  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe(
    "fireworks/deepseek-ai/DeepSeek-V4-Pro",
  );
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "openai/gpt-4.1-mini",
    DEFAULT_SELECTOR_MODEL,
    "fireworks/deepseek-ai/DeepSeek-V4-Pro",
  ]);
});

test("speculative recovery does not skip the selected route for a later same-provider candidate", async () => {
  const payload = chatTurn();
  testState.providerSoftErrorCountByModel["openai/gpt-4.1-mini"] = 1;
  testState.selectorResponse = {
    stopReason: "stop",
    content: [
      {
        type: "text",
        text: JSON.stringify({
          selected_model: "fireworks/deepseek-ai/DeepSeek-V4-Pro",
          reasoning_effort: "high",
          reason: "best current route",
        }),
      },
    ],
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: [
        "openai/gpt-4.1-mini",
        "fireworks/deepseek-ai/DeepSeek-V4-Pro",
        "openai/gpt-5.5",
      ],
      provider_keys: {
        openai: "sk-managed-openai",
        fireworks: "sk-managed-fireworks",
      },
      provider_key_sources: {
        openai: "managed",
        fireworks: "managed",
      },
      routing_strategy: "custom",
      custom_config: {
        rules: [
          { when: "simple", use: "openai/gpt-4.1-mini", thinking_level: "off" },
          {
            when: "complex",
            use: "fireworks/deepseek-ai/DeepSeek-V4-Pro",
            thinking_level: "high",
          },
          { when: "fallback", use: "openai/gpt-5.5", thinking_level: "high" },
        ],
      },
      primary_retries: 0,
      model_fallback_enabled: true,
      fallback_requires_different_provider: true,
      speculative_routing: true,
      prefix_hits: [
        chatPrefixEntry(payload, { conversation_id: "c-same-provider-fallback" }),
      ],
      evals: [],
    },
  });

  const response = await postChat(payload);
  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe(
    "fireworks/deepseek-ai/DeepSeek-V4-Pro",
  );
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "openai/gpt-4.1-mini",
    DEFAULT_SELECTOR_MODEL,
    "fireworks/deepseek-ai/DeepSeek-V4-Pro",
  ]);
});

test("a speculative selector failure keeps the incumbent for non-streaming", async () => {
  const payload = chatTurn();
  process.env.DARI_ROUTING_SELECTOR_API_KEY = "";
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      routing_strategy: "custom",
      custom_config: { rules: [{ when: "all requests", use: "openai/gpt-4.1-mini", thinking_level: "off" }] },
      speculative_routing: true,
      prefix_hits: [chatPrefixEntry(payload, { conversation_id: "c-selector-fallback" })],
    },
  });

  const response = await postChat(payload);
  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe("openai/gpt-4.1-mini");
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "openai/gpt-4.1-mini",
  ]);
  expect(testState.ingestPayloads[0]).toMatchObject({
    status: "completed",
    selected_model: "openai/gpt-4.1-mini",
    decision_details: {
      speculative_routing: {
        serving_model: "openai/gpt-4.1-mini",
        next_model: "openai/gpt-4.1-mini",
        selector_error_code: "configuration_error",
      },
    },
  });
});

test("a stale next_model falls back to the prefix's serving model", async () => {
  const payload = { ...chatTurn(), stream: true };
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      speculative_routing: true,
      prefix_hits: [
        chatPrefixEntry(payload, {
          conversation_id: "c-stale-next",
          next_model: "google/gemini-disabled",
        }),
      ],
    },
  });

  const response = await postChat(payload);
  await response.text();
  expect(response.headers.get("x-dari-selected-model")).toBe("openai/gpt-4.1-mini");
  expect(testState.providerCalls[0].model).toBe("openai/gpt-4.1-mini");
});

test("speculative stream setup failure with zero retries reports the incumbent provider", async () => {
  const payload = { ...chatTurn(), stream: true };
  testState.providerThrowOnceByModel["openai/gpt-4.1-mini"] = new Error("stream setup failed");
  process.env.DARI_ROUTING_SELECTOR_API_KEY = "";
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      routing_strategy: "custom",
      custom_config: { rules: [{ when: "all requests", use: "openai/gpt-4.1-mini", thinking_level: "off" }] },
      speculative_routing: true,
      primary_retries: 0,
      prefix_hits: [chatPrefixEntry(payload, { conversation_id: "c-setup-fallback" })],
    },
  });

  const response = await postChat(payload);
  await Bun.sleep(0);
  expect(response.status).toBe(502);
  expect(testState.providerCalls).toHaveLength(1);
  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0]).toMatchObject({
    status: "provider_error",
    selected_model: "openai/gpt-4.1-mini",
    provider_call: null,
  });
});

test("credit exhaustion disables speculation when only the incumbent key is user-owned", async () => {
  const payload = chatTurn();
  globalThis.fetch = routerFetchMock({
    resolveResponse: twoModelRouter({
      provider_keys: { openai: "sk-user-openai", anthropic: "sk-managed-anthropic" },
      provider_key_sources: { openai: "user", anthropic: "managed" },
      routing_strategy: "custom",
      custom_config: { rules: [
        { when: "simple", use: "openai/gpt-4.1-mini", thinking_level: "off" },
        { when: "complex", use: "anthropic/claude-sonnet-4-6", thinking_level: "medium" },
      ] },
      credit_exhausted: true,
      speculative_routing: true,
      prefix_hits: [chatPrefixEntry(payload, { conversation_id: "c-exhausted" })],
    }),
  });

  const response = await postChat(payload);
  expect(response.status).toBe(200);
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    DEFAULT_SELECTOR_MODEL,
    "openai/gpt-4.1-mini",
  ]);
  expect(testState.usageCalls).toHaveLength(0);
});

test("a zero-credit BYOK org keeps speculative execution on the completion path", async () => {
  const payload = chatTurn();
  globalThis.fetch = routerFetchMock({
    resolveResponse: twoModelRouter({
      provider_keys: { openai: "sk-user-openai", anthropic: "sk-user-anthropic" },
      provider_key_sources: { openai: "user", anthropic: "user" },
      routing_strategy: "custom",
      custom_config: { rules: [
        { when: "simple", use: "openai/gpt-4.1-mini", thinking_level: "off" },
        { when: "complex", use: "anthropic/claude-sonnet-4-6", thinking_level: "medium" },
      ] },
      credit_exhausted: false,
      org_credits_exhausted: true,
      speculative_routing: true,
      prefix_hits: [chatPrefixEntry(payload, { conversation_id: "c-byok-exhausted" })],
    }),
  });

  const response = await postChat(payload);
  expect(response.status).toBe(200);
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "openai/gpt-4.1-mini",
    DEFAULT_SELECTOR_MODEL,
  ]);
  expect(testState.usageCalls).toHaveLength(0);
});

test("custom speculation does not serve a previous model removed from current rules", async () => {
  const payload = { ...chatTurn(), stream: true };
  selectAnthropic();
  globalThis.fetch = routerFetchMock({
    resolveResponse: twoModelRouter({
      routing_strategy: "custom",
      custom_config: { rules: [{ when: "all", use: "anthropic/claude-sonnet-4-6", thinking_level: "medium" }] },
      speculative_routing: true,
      prefix_hits: [chatPrefixEntry(payload, { conversation_id: "c-rule-edit" })],
    }),
  });

  const response = await postChat(payload);
  await response.text();
  expect(response.headers.get("x-dari-selected-model")).toBe("anthropic/claude-sonnet-4-6");
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    DEFAULT_SELECTOR_MODEL,
    "anthropic/claude-sonnet-4-6",
  ]);
});

function chatTurn(followUp = "next question"): ChatCompletionRequest {
  return {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: followUp },
    ],
  };
}

function responsesTurn(): Record<string, unknown> {
  return {
    model: "dari/routing",
    stream: true,
    prompt_cache_key: "codex-thread-speculative",
    input: [
      { type: "message", role: "user", content: [{ type: "input_text", text: "hello" }] },
      { type: "message", role: "assistant", content: [{ type: "output_text", text: "hi" }] },
      { type: "message", role: "user", content: [{ type: "input_text", text: "harder follow-up" }] },
    ],
  };
}

function chatPrefixEntry(
  payload: Record<string, unknown>,
  overrides: Record<string, unknown> = {},
): Record<string, unknown> {
  const chain = prefixChain("rtr_managed", payload);
  const fingerprints = optionsFingerprints(payload);
  return prefixEntry(chain[1], fingerprints, overrides);
}

function responsesPrefixEntry(
  payload: Record<string, unknown>,
  overrides: Record<string, unknown> = {},
): Record<string, unknown> {
  const interaction = openAIResponsesToInteraction(payload);
  const chain = interactionPrefixChain("rtr_managed", interaction, OPENAI_TARGET);
  const chat = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "harder follow-up" },
    ],
  };
  return prefixEntry(chain[1], optionsFingerprints(chat), overrides);
}

function prefixEntry(
  hash: string,
  fingerprints: { tool_choice_fp: string; response_format_fp: string },
  overrides: Record<string, unknown>,
): Record<string, unknown> {
  return {
    hash,
    conversation_id: "c-speculative",
    model: "openai/gpt-4.1-mini",
    reasoning_bucket: "off",
    message_depth: 2,
    block_depth: 1,
    prompt_tokens: 2000,
    input_tokens: 0,
    cache_read_tokens: 1500,
    cache_write_tokens: 500,
    tool_choice_fp: fingerprints.tool_choice_fp,
    response_format_fp: fingerprints.response_format_fp,
    reason: "fast",
    updated_at: new Date().toISOString(),
    ...overrides,
  };
}

function twoModelRouter(overrides: Record<string, unknown>): Record<string, unknown> {
  return {
    organization_id: "org_1",
    enabled_models: ["openai/gpt-4.1-mini", "anthropic/claude-sonnet-4-6"],
    provider_keys: {
      openai: "sk-managed-openai",
      anthropic: "sk-managed-anthropic",
    },
    provider_key_sources: { openai: "managed", anthropic: "managed" },
    evals: [],
    ...overrides,
  };
}

function selectAnthropic(): void {
  testState.selectorResponse = {
    stopReason: "stop",
    content: [
      {
        type: "text",
        text: JSON.stringify({
          selected_model: "anthropic/claude-sonnet-4-6",
          reasoning_effort: "medium",
          reason: "needs stronger reasoning",
        }),
      },
    ],
  };
}

function successfulStream(): AsyncIterable<Record<string, unknown>> {
  return (async function* () {
    yield { type: "text_delta", contentIndex: 0, delta: "hel" };
    yield { type: "text_delta", contentIndex: 0, delta: "lo" };
    yield {
      type: "done",
      message: {
        stopReason: "stop",
        content: [{ type: "text", text: "hello" }],
        usage: { input: 4, output: 2, totalTokens: 6 },
      },
    };
  })();
}

// The provider can finish before the selector settles. The report — and the
// synchronously persisted prefix entry the next turn resolves — must still
// wait for the selector so next_model carries its next-turn choice, not the
// speculative serving pick that happened to win the race.
test("speculative non-streaming persists the selector decision when the provider wins the race", async () => {
  const payload = chatTurn("harder follow-up, slow selector");
  selectAnthropic();
  testState.selectorDelayMs = 150;
  globalThis.fetch = routerFetchMock({
    resolveResponse: twoModelRouter({
      routing_strategy: "custom",
      custom_config: {
        rules: [
          { when: "simple", use: "openai/gpt-4.1-mini", thinking_level: "off" },
          { when: "hard", use: "anthropic/claude-sonnet-4-6", thinking_level: "medium" },
        ],
      },
      speculative_routing: true,
      prefix_hits: [chatPrefixEntry(payload, { conversation_id: "c-slow-selector" })],
    }),
  });

  const response = await postChat(payload);
  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe("openai/gpt-4.1-mini");
  await Bun.sleep(0);

  const expected = {
    model: "openai/gpt-4.1-mini",
    next_model: "anthropic/claude-sonnet-4-6",
    next_reasoning_effort: "medium",
  };
  expect(testState.prefixStatePayloads[0].prefix_entry).toMatchObject(expected);
  expect(testState.ingestPayloads[0].prefix_entry).toMatchObject(expected);
});

// When the speculative primary fails and a recovery route serves the turn,
// the report — built after the selection barrier settles — must attribute
// selected_model and the prefix entry's cache ownership to the model that
// actually served, never the failed speculative pick, with next_model still
// carrying the selector's choice. Guards the barrier-before-report ordering.
test("speculative recovery attributes the report and prefix entry to the serving model", async () => {
  const payload = chatTurn("attribution check");
  testState.providerSoftErrorCountByModel["openai/gpt-4.1-mini"] = 1;
  testState.selectorDelayMs = 120;
  testState.selectorResponse = {
    stopReason: "stop",
    content: [
      {
        type: "text",
        text: JSON.stringify({
          selected_model: "fireworks/deepseek-ai/DeepSeek-V4-Pro",
          reasoning_effort: "high",
          reason: "best current route",
        }),
      },
    ],
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: ["openai/gpt-4.1-mini", "fireworks/deepseek-ai/DeepSeek-V4-Pro"],
      provider_keys: { openai: "sk-managed-openai", fireworks: "sk-managed-fireworks" },
      provider_key_sources: { openai: "managed", fireworks: "managed" },
      routing_strategy: "custom",
      custom_config: {
        rules: [
          { when: "simple", use: "openai/gpt-4.1-mini", thinking_level: "off" },
          {
            when: "complex",
            use: "fireworks/deepseek-ai/DeepSeek-V4-Pro",
            thinking_level: "high",
          },
        ],
      },
      primary_retries: 0,
      model_fallback_enabled: true,
      fallback_requires_different_provider: true,
      speculative_routing: true,
      prefix_hits: [chatPrefixEntry(payload, { conversation_id: "c-attribution" })],
      evals: [],
    },
  });

  const response = await postChat(payload);
  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe(
    "fireworks/deepseek-ai/DeepSeek-V4-Pro",
  );
  await Bun.sleep(0);

  expect(testState.ingestPayloads[0].selected_model).toBe(
    "fireworks/deepseek-ai/DeepSeek-V4-Pro",
  );
  const entry = testState.ingestPayloads[0].prefix_entry as Record<string, unknown>;
  expect(entry.model).toBe("fireworks/deepseek-ai/DeepSeek-V4-Pro");
  expect(entry.next_model).toBe("fireworks/deepseek-ai/DeepSeek-V4-Pro");
  const fastEntry = testState.prefixStatePayloads[0].prefix_entry as Record<string, unknown>;
  expect(fastEntry.model).toBe("fireworks/deepseek-ai/DeepSeek-V4-Pro");
});
