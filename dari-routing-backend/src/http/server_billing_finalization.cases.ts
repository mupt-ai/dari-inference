import { expect, test } from "bun:test";
import { drainBackgroundTelemetry } from "../telemetry/background";

import { deferred } from "../test_support/deferred";
import {
  chatPrefixEvidence,
  DEFAULT_SELECTOR_MODEL,
  postChat,
  postAnthropic,
  routerBase,
  routerFetchMock,
  testState,
  waitFor,
  waitForProviderCall,
} from "./server_test_fixture";

const ADMITTED_AT = "2026-08-31T00:00:00.123456+00:00";

test("active completion sends immutable string facts and stops legacy usage", async () => {
  installBillingPolicy("savings_v1");

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "hello" }],
  });
  expect(response.status).toBe(200);
  await response.text();
  await Bun.sleep(0);

  expect(testState.billingFinalizationPayloads).toHaveLength(1);
  const billing = testState.billingFinalizationPayloads[0];
  expect(billing).toMatchObject({
    organization_id: "org_1",
    billing_policy_version: "savings_v1",
    event_schema_version: 1,
    provider_attempts: [{
      provider: "openai",
      model: "openai/gpt-4.1-mini",
      provider_key_source: "managed",
      role: "primary",
      attempt: 1,
      outcome: "completed",
      provider_request_id: "resp_provider_1",
      provider_input_tokens: 4,
      provider_cache_read_tokens: 1,
      provider_cache_write_tokens: 0,
      provider_output_tokens: 2,
      provider_input_cost_usd: "0.0004",
      provider_cache_read_cost_usd: "0.0001",
      provider_cache_write_cost_usd: "0",
      provider_output_cost_usd: "0.0002",
      provider_cost_usd: "0.0007",
      provider_pricing_known: true,
    }],
    benchmark_pricing_known: true,
    terminal_outcome: "completed",
    admitted_at: ADMITTED_AT,
  });
  expect(typeof billing.benchmark_replay_cost_usd).toBe("string");
  expect(billing).not.toHaveProperty("customer_charge_usd");
  expect(billing).not.toHaveProperty("router_fee_usd");
  expect(testState.usageCalls).toHaveLength(0);

  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0]).toMatchObject({
    billing_policy_version: "savings_v1",
    billing_terminal_outcome: "completed",
    billing_provider_attempts: billing.provider_attempts,
    admitted_at: ADMITTED_AT,
    completed_at: billing.finalized_at,
  });
});

test("legacy completion reports its stamp but never calls canonical finalization", async () => {
  installBillingPolicy("legacy");

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "hello" }],
  });
  expect(response.status).toBe(200);
  await response.text();
  await Bun.sleep(0);

  expect(testState.billingFinalizationPayloads).toHaveLength(0);
  expect(testState.usageCalls).toHaveLength(1);
  expect(testState.ingestPayloads[0]).toMatchObject({
    billing_policy_version: "legacy",
    admitted_at: ADMITTED_AT,
  });
});

for (const providerKeySource of ["user", "subscription"] as const) {
  test(`active ${providerKeySource} non-stream disconnect aborts synchronously without retry or fallback`, async () => {
    const providerToken = `${providerKeySource}-token`;
    installBillingPolicy("savings_v1", {
      provider_keys: { openai: providerToken },
      provider_key_sources: { openai: providerKeySource },
      primary_retries: 5,
      model_fallback_enabled: true,
    });
    const providerGate = deferred<void>();
    testState.completionGate = providerGate.promise;
    const client = new AbortController();

    try {
      const responsePending = postChat(
        {
          model: "dari/routing",
          messages: [{ role: "user", content: "hello" }],
        },
        undefined,
        client.signal,
      );
      const providerCall = await waitForProviderCall(providerToken);
      expect(providerCall.signal?.aborted).toBe(false);

      client.abort();
      expect(providerCall.signal?.aborted).toBe(true);

      const response = await responsePending;
      expect(response.status).toBe(499);
      await drainBackgroundTelemetry();

      expect(
        testState.providerCalls.filter((call) => call.apiKey === providerToken),
      ).toHaveLength(1);
      expect(testState.billingFinalizationPayloads).toHaveLength(1);
      expect(testState.billingFinalizationPayloads[0]).toMatchObject({
        terminal_outcome: "customer_canceled",
        provider_attempts: [
          {
            provider_key_source: providerKeySource,
            attempt: 1,
            outcome: "customer_canceled",
            provider_request_id: null,
            usage_estimated: true,
          },
        ],
      });
      expect(testState.ingestPayloads[0]).toMatchObject({
        status: "aborted",
        error_code: "client_disconnected",
      });
    } finally {
      providerGate.resolve();
    }
  });

  test(`active ${providerKeySource} disconnect aborts a pending first stream event without retry or fallback`, async () => {
    const providerToken = `${providerKeySource}-stream-token`;
    installBillingPolicy("savings_v1", {
      provider_keys: { openai: providerToken },
      provider_key_sources: { openai: providerKeySource },
      primary_retries: 5,
      model_fallback_enabled: true,
    });
    const providerGate = deferred<void>();
    testState.streamEvents = () => gatedCompletedStream(providerGate.promise);
    const client = new AbortController();

    try {
      const responsePending = postChat(
        {
          model: "dari/routing",
          stream: true,
          messages: [{ role: "user", content: "hello" }],
        },
        undefined,
        client.signal,
      );
      const providerCall = await waitForProviderCall(providerToken);
      expect(providerCall.signal?.aborted).toBe(false);

      client.abort();
      expect(providerCall.signal?.aborted).toBe(true);

      const response = await responsePending;
      expect(response.status).toBe(499);
      await drainBackgroundTelemetry();

      expect(
        testState.providerCalls.filter((call) => call.apiKey === providerToken),
      ).toHaveLength(1);
      expect(testState.billingFinalizationPayloads[0]).toMatchObject({
        terminal_outcome: "customer_canceled",
        provider_attempts: [
          {
            provider_key_source: providerKeySource,
            attempt: 1,
            outcome: "customer_canceled",
          },
        ],
      });
    } finally {
      providerGate.resolve();
    }
  });

}

test("active managed non-stream disconnect aborts upstream and bills the prompt estimate", async () => {
  installBillingPolicy("savings_v1", { primary_retries: 5 });
  const providerGate = deferred<void>();
  testState.completionGate = providerGate.promise;
  const client = new AbortController();
  const responsePending = postChat(
    {
      model: "dari/routing",
      messages: [{ role: "user", content: "hello" }],
    },
    undefined,
    client.signal,
  );
  const providerCall = await waitForProviderCall("sk-managed-openai");
  expect(providerCall.signal).toBeDefined();

  client.abort();
  const response = await responsePending;
  expect(response.status).toBe(499);
  await drainBackgroundTelemetry();
  expect(testState.providerCalls.filter((call) => call.apiKey === "sk-managed-openai")).toHaveLength(1);
  expect(testState.billingFinalizationPayloads[0]).toMatchObject({
    terminal_outcome: "customer_canceled",
    provider_attempts: [{
      provider_key_source: "managed",
      outcome: "customer_canceled",
      provider_request_id: null,
      provider_output_tokens: 0,
      usage_estimated: true,
    }],
  });
  expect(testState.ingestPayloads[0]).toMatchObject({
    status: "aborted",
    error_code: "client_disconnected",
    prefix_entry: null,
  });
  providerGate.resolve();
});

test("active managed non-stream disconnect after the provider finished bills exact usage", async () => {
  installBillingPolicy("savings_v1", { primary_retries: 5 });
  const providerGate = deferred<void>();
  testState.completionGate = providerGate.promise;
  const client = new AbortController();
  // The client leaves while the completed message is still on its way from
  // the provider call to the runtime, so exact usage exists for the abort.
  testState.completionBeforeReturn = () => client.abort();
  const responsePending = postChat(
    {
      model: "dari/routing",
      messages: [{ role: "user", content: "hello" }],
    },
    undefined,
    client.signal,
  );
  await waitForProviderCall("sk-managed-openai");
  providerGate.resolve();

  const response = await responsePending;
  expect(response.status).toBe(499);
  await drainBackgroundTelemetry();
  expect(testState.billingFinalizationPayloads).toHaveLength(1);
  expect(testState.billingFinalizationPayloads[0]).toMatchObject({
    terminal_outcome: "customer_canceled",
    provider_attempts: [{
      provider_key_source: "managed",
      outcome: "customer_canceled",
      provider_request_id: "resp_provider_1",
      provider_input_tokens: 4,
      provider_cache_read_tokens: 1,
      provider_output_tokens: 2,
      provider_cost_usd: "0.0007",
      usage_estimated: false,
    }],
  });
  expect(testState.ingestPayloads[0]).toMatchObject({
    status: "aborted",
    error_code: "client_disconnected",
  });
});

test("active managed non-stream disconnect with an empty completion usage bills the estimate", async () => {
  installBillingPolicy("savings_v1", { primary_retries: 5 });
  const providerGate = deferred<void>();
  testState.completionGate = providerGate.promise;
  // The SDK returns an interrupted completion whose usage is all zeros: not a
  // measurement, so the prompt estimate applies rather than a free request.
  testState.providerUsageOverride = {
    input: 0,
    output: 0,
    cacheRead: 0,
    cacheWrite: 0,
    totalTokens: 0,
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
  };
  const client = new AbortController();
  testState.completionBeforeReturn = () => client.abort();
  const responsePending = postChat(
    {
      model: "dari/routing",
      messages: [{ role: "user", content: "hello" }],
    },
    undefined,
    client.signal,
  );
  await waitForProviderCall("sk-managed-openai");
  providerGate.resolve();

  const response = await responsePending;
  expect(response.status).toBe(499);
  await drainBackgroundTelemetry();
  expect(testState.billingFinalizationPayloads).toHaveLength(1);
  expect(testState.billingFinalizationPayloads[0]).toMatchObject({
    terminal_outcome: "customer_canceled",
    provider_attempts: [{
      provider_key_source: "managed",
      outcome: "customer_canceled",
      // The provider's request id is still worth keeping; only its zeroed
      // usage is replaced by the estimate.
      provider_request_id: "resp_provider_1",
      provider_output_tokens: 0,
      usage_estimated: true,
    }],
  });
});

test("active managed disconnect during the first stream event cancels before any byte", async () => {
  installBillingPolicy("savings_v1", { primary_retries: 5 });
  const providerGate = deferred<void>();
  testState.streamEvents = () => gatedCompletedStream(providerGate.promise);
  const client = new AbortController();
  const responsePending = postChat(
    {
      model: "dari/routing",
      stream: true,
      messages: [{ role: "user", content: "hello" }],
    },
    undefined,
    client.signal,
  );
  const providerCall = await waitForProviderCall("sk-managed-openai");
  expect(providerCall.signal).toBeDefined();

  client.abort();
  const response = await responsePending;
  expect(response.status).toBe(499);
  await drainBackgroundTelemetry();
  expect(testState.billingFinalizationPayloads[0]).toMatchObject({
    terminal_outcome: "customer_canceled",
    provider_attempts: [
      { provider_key_source: "managed", outcome: "customer_canceled", usage_estimated: true },
    ],
  });
  providerGate.resolve();
});

test("active customer disconnect during fallback resolution records only dispatched work", async () => {
  const payload = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "harder follow-up" },
    ],
  };
  const { chain, fingerprints } = chatPrefixEvidence(payload);
  const selectorGate = deferred<void>();
  testState.selectorGate = selectorGate.promise;
  testState.selectorResponse = {
    stopReason: "stop",
    content: [{
      type: "text",
      text: JSON.stringify({
        selected_model: "anthropic/claude-sonnet-4-6",
        reasoning_effort: "medium",
        reason: "fallback",
      }),
    }],
  };
  testState.providerSoftErrorCountByModel["openai/gpt-4.1-mini"] = 1;
  installBillingPolicy("savings_v1", {
    enabled_models: [
      "openai/gpt-4.1-mini",
      "anthropic/claude-sonnet-4-6",
    ],
    provider_keys: {
      openai: "user-openai-token",
      anthropic: "user-anthropic-token",
    },
    provider_key_sources: { openai: "user", anthropic: "user" },
    routing_strategy: "custom",
    custom_config: {
      rules: [
        {
          when: "simple requests",
          use: "openai/gpt-4.1-mini",
          thinking_level: "off",
        },
        {
          when: "hard requests",
          use: "anthropic/claude-sonnet-4-6",
          thinking_level: "medium",
        },
      ],
    },
    speculative_routing: true,
    primary_retries: 0,
    model_fallback_enabled: true,
    fallback_requires_different_provider: true,
    prefix_hits: [{
      hash: chain[1],
      conversation_id: "c-cancel-fallback-resolution",
      model: "openai/gpt-4.1-mini",
      reasoning_bucket: "off",
      message_depth: 2,
      prompt_tokens: 20,
      input_tokens: 0,
      cache_read_tokens: 10,
      cache_write_tokens: 10,
      tool_choice_fp: fingerprints.tool_choice_fp,
      response_format_fp: fingerprints.response_format_fp,
      reason: "incumbent",
      updated_at: new Date().toISOString(),
    }],
  });
  const client = new AbortController();

  const responsePending = postChat(payload, undefined, client.signal);
  await waitFor(
    () =>
      testState.providerSoftErrorCountByModel["openai/gpt-4.1-mini"] === 0 &&
      testState.providerCalls.some((call) => call.model === DEFAULT_SELECTOR_MODEL),
    "primary failure while selector remains pending",
  );
  client.abort();
  selectorGate.resolve();

  const response = await responsePending;
  expect(response.status).toBe(499);
  await drainBackgroundTelemetry();
  expect(
    testState.providerCalls.filter((call) =>
      call.model === "anthropic/claude-sonnet-4-6"
    ),
  ).toHaveLength(0);
  expect(testState.billingFinalizationPayloads).toHaveLength(1);
  expect(testState.billingFinalizationPayloads[0]).toMatchObject({
    terminal_outcome: "customer_canceled",
    provider_attempts: [
      {
        provider: "openai",
        role: "primary",
        attempt: 1,
        outcome: "provider_failed",
      },
    ],
  });
  // The report names the dispatched primary, not the undispatched fallback.
  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0]).toMatchObject({
    status: "aborted",
    selected_model: "openai/gpt-4.1-mini",
    selected_provider: "openai",
    provider_key_source: "user",
  });
});

test("managed disconnect during selection never starts provider work", async () => {
  const selectorGate = deferred<void>();
  testState.selectorGate = selectorGate.promise;
  installBillingPolicy("savings_v1", {
    routing_strategy: "custom",
    custom_config: {
      rules: [{
        when: "all requests",
        use: "openai/gpt-4.1-mini",
        thinking_level: "off",
      }],
    },
    speculative_routing: false,
  });
  const client = new AbortController();
  const responsePending = postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "hello" }],
  }, undefined, client.signal);

  await waitFor(
    () => testState.providerCalls.some((call) =>
      call.model === DEFAULT_SELECTOR_MODEL
    ),
    "selector request before managed provider dispatch",
  );
  expect(
    testState.providerCalls.filter((call) =>
      call.model !== DEFAULT_SELECTOR_MODEL
    ),
  ).toHaveLength(0);

  client.abort();
  selectorGate.resolve();

  const response = await responsePending;
  expect(response.status).toBe(499);
  await drainBackgroundTelemetry();
  expect(
    testState.providerCalls.filter((call) =>
      call.model !== DEFAULT_SELECTOR_MODEL
    ),
  ).toHaveLength(0);
  expect(testState.billingFinalizationPayloads).toHaveLength(1);
  expect(testState.billingFinalizationPayloads[0]).toMatchObject({
    terminal_outcome: "customer_canceled",
    provider_attempts: [],
  });
});

test("active non-stream terminal translation failure preserves exact provider usage", async () => {
  installBillingPolicy("savings_v1");
  testState.completionResponseOverride = malformedTerminalMessage(
    "malformed_nonstream",
  );

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "hello" }],
  });

  expect(response.status).toBe(502);
  await drainBackgroundTelemetry();
  expect(testState.billingFinalizationPayloads).toHaveLength(1);
  expect(testState.billingFinalizationPayloads[0]).toMatchObject({
    terminal_outcome: "provider_failed",
    provider_attempts: [{
      attempt: 1,
      outcome: "provider_failed",
      provider_request_id: "malformed_nonstream",
      provider_input_tokens: 9,
      provider_cache_read_tokens: 2,
      provider_cache_write_tokens: 1,
      provider_output_tokens: 3,
      provider_input_cost_usd: "0.0009",
      provider_cache_read_cost_usd: "0.0002",
      provider_cache_write_cost_usd: "0.0001",
      provider_output_cost_usd: "0.0003",
      provider_cost_usd: "0.0015",
      provider_pricing_known: true,
    }],
  });
});

test("active stream terminal translation failure preserves exact provider usage", async () => {
  installBillingPolicy("savings_v1");
  testState.streamEvents = () => (async function* () {
    yield { type: "text_delta", contentIndex: 0, delta: "partial" };
    yield {
      type: "done",
      message: malformedTerminalMessage("malformed_stream"),
    };
  })();

  const response = await postChat({
    model: "dari/routing",
    stream: true,
    messages: [{ role: "user", content: "hello" }],
  });
  expect(response.status).toBe(200);
  expect(await response.text()).toContain("provider_execution_failed");
  await drainBackgroundTelemetry();

  expect(testState.billingFinalizationPayloads).toHaveLength(1);
  expect(testState.billingFinalizationPayloads[0]).toMatchObject({
    terminal_outcome: "provider_failed",
    provider_attempts: [{
      attempt: 1,
      outcome: "provider_failed",
      provider_request_id: "malformed_stream",
      provider_cost_usd: "0.0015",
      provider_pricing_known: true,
    }],
  });
});

test("Claude Code read-only re-resolution preserves the first active admission", async () => {
  const resolveBodies: Record<string, unknown>[] = [];
  globalThis.fetch = routerFetchMock({
    resolveBodyCheck: (body) => {
      resolveBodies.push(body);
    },
    resolveResponse: (body) => ({
      ...routerBase,
      speculative_routing: false,
      evals: [],
      model_prices: {
        "openai/gpt-4.1-mini": {
          input: 3,
          output: 15,
          cached_input: 0.3,
          cache_write: 3.75,
        },
      },
      ...(body.admission
        ? {
            billing_policy_version: "savings_v1",
            admitted_at: ADMITTED_AT,
            credit_exhausted: false,
            org_credits_exhausted: false,
          }
        : {
            // The historical ledger can disagree after active admission. The
            // conversation-only lookup must not replace the first gate.
            credit_exhausted: true,
            org_credits_exhausted: true,
          }),
    }),
  });

  const response = await postAnthropic(
    {
      model: "dari/routing",
      max_tokens: 256,
      messages: [{ role: "user", content: "hello" }],
    },
    {
      "user-agent": "claude-cli/2.1.225 (external, cli)",
      "x-app": "cli",
      "x-claude-code-session-id": "11111111-2222-4333-8444-555555555555",
    },
  );
  expect(response.status).toBe(200);
  await response.text();
  await drainBackgroundTelemetry();

  expect(resolveBodies).toHaveLength(2);
  expect(resolveBodies[0].admission).toEqual({
    request_id: testState.billingFinalizationPayloads[0].request_id,
    kind: "routed_inference",
  });
  expect(resolveBodies[1]).not.toHaveProperty("admission");
  expect(resolveBodies[1]).toHaveProperty("conversation_id");
  expect(testState.selectorRequests).toHaveLength(1);
  expect(
    testState.providerCalls.filter((call) => call.apiKey !== "sk-selector"),
  ).toHaveLength(1);
  expect(testState.billingFinalizationPayloads).toHaveLength(1);
  expect(testState.billingFinalizationPayloads[0]).toMatchObject({
    billing_policy_version: "savings_v1",
    admitted_at: ADMITTED_AT,
    terminal_outcome: "completed",
  });
  expect(testState.ingestPayloads[0]).toMatchObject({
    billing_policy_version: "savings_v1",
    admitted_at: ADMITTED_AT,
  });
  expect(testState.usageCalls).toHaveLength(0);
});

test("active managed cancellation aborts upstream and finalizes the delivered estimate", async () => {
  installBillingPolicy("savings_v1");
  const providerGate = deferred<void>();
  const providerWaiting = deferred<void>();
  let providerClosed = false;
  testState.streamEvents = () => (async function* () {
    try {
      yield { type: "text_delta", contentIndex: 0, delta: "delivered" };
      providerWaiting.resolve();
      await providerGate.promise;
      yield { type: "text_delta", contentIndex: 0, delta: "not-delivered" };
    } finally {
      providerClosed = true;
    }
  })();

  const response = await postChat({
    model: "dari/routing",
    stream: true,
    messages: [{ role: "user", content: "hello" }],
  });
  const reader = response.body?.getReader();
  if (!reader) throw new Error("Expected a streaming response body.");
  await reader.read();
  await providerWaiting.promise;
  await reader.cancel();
  await drainBackgroundTelemetry();

  // Finalized at the disconnect from what was delivered: nine characters is
  // two estimated output tokens. The provider's later events are never read.
  expect(testState.billingFinalizationPayloads).toHaveLength(1);
  expect(testState.billingFinalizationPayloads[0]).toMatchObject({
    billing_policy_version: "savings_v1",
    terminal_outcome: "customer_canceled",
    provider_attempts: [{
      provider: "openai",
      model: "openai/gpt-4.1-mini",
      provider_key_source: "managed",
      role: "primary",
      attempt: 1,
      outcome: "customer_canceled",
      provider_request_id: null,
      provider_output_tokens: 2,
      usage_estimated: true,
    }],
  });
  expect(testState.usageCalls).toHaveLength(0);
  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0]).toMatchObject({
    status: "aborted",
    error_code: "client_disconnected",
    provider_key_source: "managed",
  });
  expect(JSON.parse(String(testState.ingestPayloads[0].client_response_json))).toMatchObject({
    type: "dari.stream_partial",
    protocol: "openai_chat",
  });

  providerGate.resolve();
  await Bun.sleep(0);
  expect(providerClosed).toBe(true);
  expect(testState.billingFinalizationPayloads).toHaveLength(1);
});

for (const providerKeySource of ["user", "subscription"] as const) {
  test(`active ${providerKeySource} cancellation aborts upstream and finalizes the delivered estimate`, async () => {
    installBillingPolicy("savings_v1", {
      provider_keys: { openai: `${providerKeySource}-token` },
      provider_key_sources: { openai: providerKeySource },
    });
    const providerGate = deferred<void>();
    const providerWaiting = deferred<void>();
    let providerClosed = false;
    testState.streamEvents = () => (async function* () {
      try {
        yield { type: "text_delta", contentIndex: 0, delta: "delivered" };
        providerWaiting.resolve();
        await providerGate.promise;
        yield {
          type: "done",
          message: {
            responseId: "must_not_be_reported",
            stopReason: "stop",
            usage: {
              input: 50,
              output: 20,
              cost: {
                input: 0.005,
                output: 0.002,
                cacheRead: 0,
                cacheWrite: 0,
                total: 0.007,
              },
            },
            content: [{ type: "text", text: "completed after abort" }],
          },
        };
      } finally {
        providerClosed = true;
      }
    })();

    const response = await postChat({
      model: "dari/routing",
      stream: true,
      messages: [{ role: "user", content: "hello" }],
    });
    const reader = response.body?.getReader();
    if (!reader) throw new Error("Expected a streaming response body.");
    await reader.read();
    await providerWaiting.promise;
    await reader.cancel();
    await drainBackgroundTelemetry();

    expect(testState.billingFinalizationPayloads).toHaveLength(1);
    expect(testState.billingFinalizationPayloads[0]).toMatchObject({
      billing_policy_version: "savings_v1",
      terminal_outcome: "customer_canceled",
      provider_attempts: [{
        provider: "openai",
        model: "openai/gpt-4.1-mini",
        provider_key_source: providerKeySource,
        provider_request_id: null,
        provider_output_tokens: 2,
        usage_estimated: true,
        outcome: "customer_canceled",
      }],
    });
    expect(testState.usageCalls).toHaveLength(0);
    expect(testState.ingestPayloads[0]).toMatchObject({
      status: "aborted",
      provider_key_source: providerKeySource,
      provider_call: { usage: { output_tokens: 2 } },
    });

    providerGate.resolve();
    await waitFor(() => providerClosed, "provider stream to close after abort");
    expect(providerClosed).toBe(true);
    expect(testState.billingFinalizationPayloads).toHaveLength(1);
  });
}

function gatedCompletedStream(
  gate: Promise<void>,
): AsyncIterable<Record<string, unknown>> {
  return (async function* () {
    await gate;
    yield { type: "text_delta", contentIndex: 0, delta: "hello" };
    yield {
      type: "done",
      message: {
        responseId: "resp_provider_after_gate",
        stopReason: "stop",
        usage: {
          input: 4,
          output: 2,
          cacheRead: 1,
          cacheWrite: 0,
          totalTokens: 7,
          cost: {
            input: 0.0004,
            output: 0.0002,
            cacheRead: 0.0001,
            cacheWrite: 0,
            total: 0.0007,
          },
        },
        content: [{ type: "text", text: "hello" }],
      },
    };
  })();
}

function malformedTerminalMessage(responseId: string): Record<string, unknown> {
  return {
    responseId,
    stopReason: "stop",
    usage: {
      input: 9,
      output: 3,
      cacheRead: 2,
      cacheWrite: 1,
      totalTokens: 15,
      cost: {
        input: 0.0009,
        output: 0.0003,
        cacheRead: 0.0002,
        cacheWrite: 0.0001,
        total: 0.0015,
      },
    },
    content: "malformed",
  };
}

function installBillingPolicy(
  billingPolicyVersion: "legacy" | "savings_v1",
  overrides: Record<string, unknown> = {},
): void {
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      billing_policy_version: billingPolicyVersion,
      admitted_at: ADMITTED_AT,
      evals: [],
      model_prices: {
        "openai/gpt-4.1-mini": {
          input: 3,
          output: 15,
          cached_input: 0.3,
          cache_write: 3.75,
        },
      },
      ...overrides,
    },
  });
}
