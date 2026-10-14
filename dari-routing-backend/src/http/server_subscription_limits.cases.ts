import { expect, test } from "bun:test";

import {
  postAnthropic,
  postChat,
  routerBase,
  routerFetchMock,
  testState,
} from "./server_test_fixture";
import { CLAUDE_CODE_CLIENT_HEADERS } from "./server_anthropic_test_support";

const RESET_SECONDS = Math.floor(Date.now() / 1000) + 3 * 3600;
const RESET_ISO = new Date(RESET_SECONDS * 1000).toISOString();

function claudeCodeLimitResponse(): Response {
  return Response.json(
    { type: "error", error: { type: "rate_limit_error", message: "You have exceeded your usage limit." } },
    {
      status: 429,
      headers: {
        "anthropic-ratelimit-unified-status": "rejected",
        "anthropic-ratelimit-unified-reset": String(RESET_SECONDS),
        "anthropic-ratelimit-unified-representative-claim": "five_hour",
      },
    },
  );
}

function codexLimitResponse(): Response {
  return Response.json(
    { error: { code: "usage_limit_reached", message: "You've hit your usage limit.", plan_type: "Plus", resets_at: RESET_SECONDS } },
    { status: 429 },
  );
}

function subscriptionRouter(overrides: Record<string, unknown>): Record<string, unknown> {
  return {
    ...routerBase,
    enabled_models: ["anthropic/claude-sonnet-4-6", "openai/gpt-4.1-mini"],
    provider_keys: { anthropic: "sk-ant-oat-subscription", openai: "sk-managed-openai" },
    provider_key_sources: { anthropic: "subscription", openai: "managed" },
    model_configs: {
      "anthropic/claude-sonnet-4-6": {
        provider: "anthropic",
        native_model_id: "claude-sonnet-4-6",
        api: "anthropic-messages",
        cost: { input: 3, output: 15 },
      },
    },
    primary_retries: 2,
    model_fallback_enabled: true,
    fallback_requires_different_provider: true,
    ...overrides,
  };
}

function selectClaude(): void {
  testState.selectorResponse = {
    stopReason: "stop",
    content: [{
      type: "text",
      text: JSON.stringify({ selected_model: "anthropic/claude-sonnet-4-6", reasoning_effort: "medium", reason: "best fit" }),
    }],
  };
}

test("an exhausted Claude Code subscription skips retries, tells the control plane, and falls back", async () => {
  testState.providerHttpErrorOnceByModel["anthropic/claude-sonnet-4-6"] = claudeCodeLimitResponse;
  selectClaude();
  globalThis.fetch = routerFetchMock({ resolveResponse: subscriptionRouter({}) });

  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe("openai/gpt-4.1-mini");
  // No retry on the exhausted token: one primary attempt, then the fallback.
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "openai/gpt-5.6-luna",
    "anthropic/claude-sonnet-4-6",
    "openai/gpt-4.1-mini",
  ]);
  expect(testState.subscriptionUnavailableCalls).toEqual([{
    user_id: "usr_attributed",
    oauth_provider: "anthropic_claude_code",
    unavailable_until: RESET_ISO,
    reason: "Claude Code five hour usage limit reached.",
  }]);
  expect(testState.ingestPayloads[0]).toMatchObject({
    status: "completed",
    selected_model: "openai/gpt-4.1-mini",
    decision_details: {
      fallback_model: "openai/gpt-4.1-mini",
      provider_attempts: [
        { model: "anthropic/claude-sonnet-4-6", role: "primary", attempt: 1, outcome: "error" },
        { model: "openai/gpt-4.1-mini", role: "fallback", attempt: 1, outcome: "completed" },
      ],
    },
    billing_provider_attempts: [
      { provider: "anthropic", provider_key_source: "subscription", role: "primary", outcome: "provider_failed" },
      { provider: "openai", provider_key_source: "managed", role: "fallback", outcome: "completed" },
    ],
  });
});

test("Claude Code gets a rate_limit_error with the reset time when no fallback can serve", async () => {
  testState.providerHttpErrorOnceByModel["anthropic/claude-sonnet-4-6"] = claudeCodeLimitResponse;
  selectClaude();
  globalThis.fetch = routerFetchMock({
    resolveResponse: subscriptionRouter({ model_fallback_enabled: false }),
  });

  const response = await postAnthropic(
    {
      model: "dari/routing",
      max_tokens: 100,
      messages: [{ role: "user", content: "hello" }],
      stream: true,
    },
    CLAUDE_CODE_CLIENT_HEADERS,
  );

  expect(response.status).toBe(429);
  expect(Number(response.headers.get("retry-after"))).toBeGreaterThan(3 * 3600 - 60);
  expect(await response.json()).toEqual({
    type: "error",
    error: {
      type: "rate_limit_error",
      message: `Your Claude Code subscription usage limit is reached. It resets at ${RESET_ISO}. `
        + "Mark it available early at https://app.dari.dev/credentials.",
      code: "subscription_usage_limit",
    },
  });
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "openai/gpt-5.6-luna",
    "anthropic/claude-sonnet-4-6",
  ]);
  expect(testState.subscriptionUnavailableCalls).toHaveLength(1);
  expect(testState.ingestPayloads[0]).toMatchObject({
    status: "provider_error",
    error_code: "subscription_usage_limit",
  });
});

test("an exhausted ChatGPT subscription is reported with the Codex reset time", async () => {
  testState.providerHttpErrorOnceByModel["openai/gpt-4.1-mini"] = codexLimitResponse;
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      provider_keys: { openai: "chatgpt-oauth", "openai-codex": "chatgpt-oauth" },
      provider_key_sources: { openai: "subscription", "openai-codex": "subscription" },
      model_configs: {
        "openai/gpt-4.1-mini": {
          provider: "openai-codex",
          native_model_id: "gpt-4.1-mini",
          api: "openai-codex-responses",
          base_url: "https://chatgpt.com/backend-api",
          cost: { input: 1, output: 2 },
        },
      },
      primary_retries: 1,
    },
  });

  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });

  expect(response.status).toBe(429);
  expect(response.headers.get("retry-after")).toBeTruthy();
  expect(await response.json()).toEqual({
    error: {
      message: `Your ChatGPT subscription usage limit is reached. It resets at ${RESET_ISO}. `
        + "Mark it available early at https://app.dari.dev/credentials.",
      type: "rate_limit_error",
      code: "subscription_usage_limit",
    },
    usage: { cost: null },
  });
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "openai/gpt-5.6-luna",
    "openai/gpt-4.1-mini",
  ]);
  expect(testState.subscriptionUnavailableCalls).toEqual([{
    user_id: "usr_attributed",
    oauth_provider: "openai_codex",
    unavailable_until: RESET_ISO,
    reason: "ChatGPT usage limit reached (plus plan).",
  }]);
});

test("the production Codex usage-limit stream error holds the subscription without retrying", async () => {
  testState.streamEvents = (model) => ({
    async *[Symbol.asyncIterator]() {
      if (model === "openai/gpt-4.1-mini") {
        yield {
          type: "error",
          error: {
            stopReason: "error",
            errorMessage: "Codex error: The usage limit has been reached",
            content: [],
          },
        };
        return;
      }
      yield { type: "text_delta", contentIndex: 0, delta: "unexpected fallback" };
      yield { type: "done", message: { stopReason: "stop" } };
    },
  });
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      provider_keys: { openai: "chatgpt-oauth", "openai-codex": "chatgpt-oauth" },
      provider_key_sources: { openai: "subscription", "openai-codex": "subscription" },
      model_configs: {
        "openai/gpt-4.1-mini": {
          provider: "openai-codex",
          native_model_id: "gpt-4.1-mini",
          api: "openai-codex-responses",
          base_url: "https://chatgpt.com/backend-api",
          cost: { input: 1, output: 2 },
        },
      },
      primary_retries: 2,
      model_fallback_enabled: false,
    },
  });

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "hello" }],
    stream: true,
  });

  expect(response.status).toBe(429);
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "openai/gpt-5.6-luna",
    "openai/gpt-4.1-mini",
  ]);
  expect(testState.subscriptionUnavailableCalls).toEqual([{
    user_id: "usr_attributed",
    oauth_provider: "openai_codex",
    unavailable_until: expect.any(String),
    reason: "ChatGPT usage limit reached.",
  }]);
  expect(testState.ingestPayloads[0]).toMatchObject({
    status: "provider_error",
    error_code: "subscription_usage_limit",
  });
});

test("a subscription 429 without a rejected unified window stays a retryable provider error", async () => {
  testState.providerHttpErrorOnceByModel["anthropic/claude-sonnet-4-6"] = () =>
    Response.json(
      { type: "error", error: { type: "rate_limit_error", message: "Too many requests" } },
      { status: 429, headers: { "anthropic-ratelimit-unified-status": "allowed" } },
    );
  selectClaude();
  globalThis.fetch = routerFetchMock({ resolveResponse: subscriptionRouter({ primary_retries: 1 }) });

  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe("anthropic/claude-sonnet-4-6");
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "openai/gpt-5.6-luna",
    "anthropic/claude-sonnet-4-6",
    "anthropic/claude-sonnet-4-6",
  ]);
  expect(testState.subscriptionUnavailableCalls).toEqual([]);
});
