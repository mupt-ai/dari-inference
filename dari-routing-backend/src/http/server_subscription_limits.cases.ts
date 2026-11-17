import { expect, test } from "bun:test";

import {
  handleRequest,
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

test("an exhausted Claude Code subscription skips retries and tells the control plane", async () => {
  testState.providerHttpErrorOnceByModel["anthropic/claude-sonnet-4-6"] = claudeCodeLimitResponse;
  selectClaude();
  globalThis.fetch = routerFetchMock({ resolveResponse: subscriptionRouter({}) });

  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });

  // The next resolve serves the model's API credential when the router allows
  // subscription API fallback; this turn never switches to another model.
  expect(response.status).toBe(429);
  await response.text();
  // No retry on the exhausted token: one primary attempt.
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "openai/gpt-5.6-luna",
    "anthropic/claude-sonnet-4-6",
  ]);
  expect(testState.subscriptionUnavailableCalls).toEqual([{
    user_id: "usr_attributed",
    oauth_provider: "anthropic_claude_code",
    unavailable_until: RESET_ISO,
    reason: "Claude Code five hour usage limit reached.",
  }]);
  expect(testState.ingestPayloads[0]).toMatchObject({
    status: "provider_error",
    selected_model: "anthropic/claude-sonnet-4-6",
    error_code: "subscription_usage_limit",
    decision_details: {
      provider_attempts: [
        { model: "anthropic/claude-sonnet-4-6", attempt: 1, outcome: "error" },
      ],
    },
    billing_provider_attempts: [
      { provider: "anthropic", provider_key_source: "subscription", role: "primary", outcome: "provider_failed" },
    ],
  });
});

// A plan can cap one model family on its own (a weekly Opus or Fable limit).
// Only that model is held; the same turn uses another plan when available.
for (const anotherPlan of [false, true]) test(`a Claude Code model limit ${anotherPlan ? "fails over immediately" : "asks for a retry when no plan remains"}`, async () => {
  testState.providerHttpErrorOnceByModel["anthropic/claude-sonnet-4-6"] = () => Response.json(
    { type: "error", error: { type: "rate_limit_error", message: "You have exceeded your usage limit." } },
    {
      status: 429,
      headers: {
        "anthropic-ratelimit-unified-status": "rejected",
        "anthropic-ratelimit-unified-reset": String(RESET_SECONDS),
        "anthropic-ratelimit-unified-representative-claim": "seven_day_sonnet",
      },
    },
  );
  testState.subscriptionHold = (payload) => ({ updated: true, next_available: payload.model !== undefined });
  testState.nextSubscription = (payload) => {
    expect(payload).toEqual({ user_id: "usr_attributed", oauth_provider: "anthropic_claude_code", model: "anthropic/claude-sonnet-4-6" });
    return anotherPlan ? { credential_id: "cred_other", api_key: "sk-ant-oat-other" } : {};
  };
  selectClaude();
  globalThis.fetch = routerFetchMock({ resolveResponse: subscriptionRouter({}) });

  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });

  if (anotherPlan) {
    expect(response.status).toBe(200);
    await response.text();
    expect(testState.providerCalls.filter((call) => call.model === "anthropic/claude-sonnet-4-6").map((call) => call.apiKey))
      .toEqual(["sk-ant-oat-subscription", "sk-ant-oat-other"]);
  } else {
    expect(response.status).toBe(503);
    expect(response.headers.get("retry-after")).toBe("1");
    expect(await response.text()).toContain("usage limit for anthropic/claude-sonnet-4-6 is reached");
  }
  expect(testState.subscriptionUnavailableCalls).toEqual([{
    user_id: "usr_attributed",
    oauth_provider: "anthropic_claude_code",
    model: "anthropic/claude-sonnet-4-6",
    unavailable_until: RESET_ISO,
    reason: "Claude Code seven day sonnet usage limit reached.",
  }]);
});

test("Claude Code gets a rate_limit_error with the reset time", async () => {
  testState.providerHttpErrorOnceByModel["anthropic/claude-sonnet-4-6"] = claudeCodeLimitResponse;
  selectClaude();
  globalThis.fetch = routerFetchMock({ resolveResponse: subscriptionRouter({}) });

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
        + "Mark it available early at https://app.dari.dev/credentials."
        + " To keep going now, add another Claude Code subscription at https://app.dari.dev/credentials?buy=anthropic_claude_code.",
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
  // Codex shows only its own usage-limit notice, with this promo message.
  expect(response.headers.get("x-codex-promo-message")).toBe(
    "Add another ChatGPT subscription at https://app.dari.dev/credentials?buy=openai_codex",
  );
  expect(await response.json()).toEqual({
    error: {
      message: `Your ChatGPT subscription usage limit is reached. It resets at ${RESET_ISO}. `
        + "Mark it available early at https://app.dari.dev/credentials."
        + " To keep going now, add another ChatGPT subscription at https://app.dari.dev/credentials?buy=openai_codex.",
      type: "usage_limit_reached",
      code: "subscription_usage_limit",
      resets_at: RESET_SECONDS,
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

test("an exhausted Muse Code subscription is held until Meta's reset and named in the error", async () => {
  testState.providerHttpErrorOnceByModel["meta/muse-spark-1.3"] = () => Response.json(
    { error: { code: "rate_limit_exceeded", message: "Usage limit reached.", resets_at: RESET_SECONDS } },
    { status: 429 },
  );
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      enabled_models: ["meta/muse-spark-1.3"],
      provider_keys: { meta: "muse-minted-key" },
      provider_key_sources: { meta: "subscription" },
      model_configs: {
        "meta/muse-spark-1.3": {
          provider: "meta",
          native_model_id: "muse-spark-1.3",
          api: "openai-responses",
          base_url: "https://api.meta.ai/v1",
          cost: { input: 1.25, output: 4.25 },
        },
      },
      primary_retries: 2,
    },
  });

  const response = await postChat(
    { model: "dari/model/meta/muse-spark-1.3", messages: [{ role: "user", content: "hello" }] },
    { "x-client-id": "tbh:exec" },
  );

  expect(response.status).toBe(429);
  expect((await response.json() as { error: { message: string } }).error.message).toStartWith(
    `Your Muse Code subscription usage limit is reached. It resets at ${RESET_ISO}.`,
  );
  // No retry on the exhausted plan.
  expect(testState.providerCalls.map((call) => call.model)).toEqual(["meta/muse-spark-1.3"]);
  expect(testState.subscriptionUnavailableCalls).toEqual([{
    user_id: "usr_attributed",
    oauth_provider: "meta_muse",
    unavailable_until: RESET_ISO,
    reason: "Muse Code usage limit reached.",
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
      yield { type: "text_delta", contentIndex: 0, delta: "must not run" };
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

// A stand-in for the control plane's subscription store: the active
// subscription serves every resolve until a hold moves routing to the next.
function connectedSubscriptions(provider: "anthropic" | "openai-codex", keys: string[]) {
  const store = { active: 0, held: new Set<number>() };
  testState.subscriptionHold = (payload) => {
    const index = keys.findIndex((_, i) => `cred_${i}` === payload.credential_id);
    if (index < 0) return { updated: false, next_available: false };
    store.held.add(index);
    for (let offset = 1; offset <= keys.length; offset += 1) {
      const next = (index + offset) % keys.length;
      if (!store.held.has(next)) {
        store.active = next;
        return { updated: true, next_available: true };
      }
    }
    return { updated: true, next_available: false };
  };
  const resolve = (router: Record<string, unknown>) => () => {
    const key = keys[store.active]!;
    const aliases = provider === "openai-codex" ? ["openai", "openai-codex"] : ["anthropic"];
    return {
      ...router,
      provider_keys: { ...(router.provider_keys as object), ...Object.fromEntries(aliases.map((p) => [p, key])) },
      subscription_credential_ids: Object.fromEntries(aliases.map((p) => [p, `cred_${store.active}`])),
    };
  };
  return { store, resolve };
}

test("Claude Code stays on one subscription until its usage limit, then switches and stays", async () => {
  selectClaude();
  const subscriptions = connectedSubscriptions("anthropic", ["sk-ant-oat-first", "sk-ant-oat-second"]);
  globalThis.fetch = routerFetchMock({ resolveResponse: subscriptions.resolve(subscriptionRouter({})) });
  const claudeKeys = () => testState.providerCalls
    .filter((call) => call.model === "anthropic/claude-sonnet-4-6")
    .map((call) => call.apiKey);
  const send = () => postAnthropic(
    { model: "dari/routing", max_tokens: 100, messages: [{ role: "user", content: "hello" }] },
    CLAUDE_CODE_CLIENT_HEADERS,
  );

  expect((await send()).status).toBe(200);
  expect((await send()).status).toBe(200);
  expect(claudeKeys()).toEqual(["sk-ant-oat-first", "sk-ant-oat-first"]);

  testState.providerHttpErrorOnceByModel["anthropic/claude-sonnet-4-6"] = claudeCodeLimitResponse;
  const exhausted = await send();
  // The client's retry lands on the next subscription, so no retry runs on
  // the exhausted token and no other model is tried.
  expect(exhausted.status).toBe(503);
  expect(exhausted.headers.get("retry-after")).toBe("1");
  expect(await exhausted.json()).toEqual({
    type: "error",
    error: {
      type: "api_error",
      message: "Your Claude Code subscription usage limit is reached. "
        + "Dari switched to your next connected Claude Code subscription; retry the request.",
      code: "subscription_switched",
    },
  });
  expect(testState.subscriptionUnavailableCalls).toEqual([{
    user_id: "usr_attributed",
    oauth_provider: "anthropic_claude_code",
    credential_id: "cred_0",
    unavailable_until: RESET_ISO,
    reason: "Claude Code five hour usage limit reached.",
  }]);
  expect(testState.providerCalls.some((call) => call.model === "openai/gpt-4.1-mini")).toBe(false);

  expect((await send()).status).toBe(200);
  expect((await send()).status).toBe(200);
  expect(claudeKeys()).toEqual([
    "sk-ant-oat-first",
    "sk-ant-oat-first",
    "sk-ant-oat-first",
    "sk-ant-oat-second",
    "sk-ant-oat-second",
  ]);
  expect(subscriptions.store.active).toBe(1);
});

test("Codex switches ChatGPT subscriptions on usage_limit_reached and reports the limit once all are exhausted", async () => {
  const subscriptions = connectedSubscriptions("openai-codex", ["chatgpt-first", "chatgpt-second"]);
  const router = {
    ...routerBase,
    enabled_models: ["openai/gpt-4.1-mini"],
    provider_keys: {},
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
  };
  globalThis.fetch = routerFetchMock({ resolveResponse: subscriptions.resolve(router) });
  const send = () => postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });
  const codexKeys = () => testState.providerCalls
    .filter((call) => call.model === "openai/gpt-4.1-mini")
    .map((call) => call.apiKey);

  testState.providerHttpErrorOnceByModel["openai/gpt-4.1-mini"] = codexLimitResponse;
  const switched = await send();
  expect(switched.status).toBe(503);
  expect((await switched.json() as { error: { code: string } }).error.code).toBe("subscription_switched");
  expect((await send()).status).toBe(200);
  expect((await send()).status).toBe(200);
  expect(codexKeys()).toEqual(["chatgpt-first", "chatgpt-second", "chatgpt-second"]);

  testState.providerHttpErrorOnceByModel["openai/gpt-4.1-mini"] = codexLimitResponse;
  const exhausted = await send();
  // With every subscription held, today's usage-limit error is unchanged.
  expect(exhausted.status).toBe(429);
  expect((await exhausted.json() as { error: { code: string } }).error.code).toBe("subscription_usage_limit");
  expect(testState.subscriptionUnavailableCalls.map((call) => call.credential_id)).toEqual(["cred_0", "cred_1"]);
});

test("exhausted credits still serve a subscription and narrow routing to it", async () => {
  selectClaude();
  globalThis.fetch = routerFetchMock({ resolveResponse: subscriptionRouter({ credit_exhausted: true }) });

  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });

  expect(response.status).toBe(200);
  // The managed OpenAI model needs credits, so the selector never sees it.
  const selectorInput = JSON.stringify(testState.selectorRequests);
  expect(selectorInput).toContain("anthropic/claude-sonnet-4-6");
  expect(selectorInput).not.toContain("openai/gpt-4.1-mini");
  expect(response.headers.get("x-dari-selected-model")).toBe("anthropic/claude-sonnet-4-6");
  expect(testState.usageCalls).toHaveLength(0);
});

test("Muse Code's model list resolves the router named in its path", async () => {
  globalThis.fetch = routerFetchMock({
    // The fixture asserts the resolve URL names rtr_managed.
    resolveBodyCheck: (body) => {
      expect(body.api_key).toBe("dak_router");
    },
    resolveResponse: { ...routerBase, enabled_models: ["meta/muse-spark-1.3"] },
  });

  const response = await handleRequest(new Request("https://routing.test/rtr_managed/muse-code/models", {
    headers: { Authorization: "Bearer dak_router", "x-client-id": "tbh:tui" },
  }));

  expect(response.status).toBe(200);
  expect(await response.json()).toEqual({
    data: [
      { id: "dari/routing", display_label: "Dari Routing", is_default: true },
      { id: "dari/model/meta/muse-spark-1.3", display_label: "meta/muse-spark-1.3", is_default: false },
    ],
  });
});
