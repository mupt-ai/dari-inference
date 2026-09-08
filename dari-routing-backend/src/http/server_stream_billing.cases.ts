import { expect, test } from "bun:test";

import {
  postChat,
  routerBase,
  routerFetchMock,
  testState,
} from "./server_test_fixture";

test("streamed completions report completed with a prefix entry", async () => {
  testState.streamEvents = () =>
    (async function* () {
      yield { type: "text_delta", contentIndex: 0, delta: "hello" };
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

  expect(testState.ingestPayloads).toHaveLength(1);
  const ingest = testState.ingestPayloads[0];
  expect(ingest.status).toBe("completed");
  expect(ingest.stream).toBe(true);
  // The log's response body is reconstructed from the final stream message.
  expect(String(ingest.client_response_json)).toContain("hello");
  expect(ingest.prefix_entry).not.toBeNull();
  expect(ingest.provider_call).toMatchObject({
    stop_reason: "stop",
    usage: { input_tokens: 4, output_tokens: 2, total_tokens: 6 },
  });
});

test("managed client disconnect aborts upstream and bills the delivered estimate", async () => {
  let release: () => void = () => {};
  let providerStreamClosed = false;
  testState.streamEvents = () =>
    (async function* () {
      try {
        yield { type: "text_delta", contentIndex: 0, delta: "hel" };
        // Hold the stream open so the client cancel wins the race.
        await new Promise<void>((resolve) => {
          release = resolve;
        });
        yield { type: "text_delta", contentIndex: 0, delta: "lo" };
      } finally {
        providerStreamClosed = true;
      }
    })();

  const response = await postChat({ model: "dari/routing", stream: true, messages: [{ role: "user", content: "hello" }] });
  expect(response.status).toBe(200);
  const reader = response.body!.getReader();
  await reader.read();
  await reader.cancel();
  await Bun.sleep(0);

  expect(testState.ingestPayloads).toHaveLength(1);
  const ingest = testState.ingestPayloads[0];
  expect(ingest.status).toBe("aborted");
  expect(ingest.error_code).toBe("client_disconnected");
  // "hel" is three characters: one estimated output token, flagged as such.
  expect(ingest.provider_call).toMatchObject({
    stop_reason: "aborted",
    usage: { output_tokens: 1 },
  });
  expect(JSON.parse(String(ingest.client_response_json))).toMatchObject({
    type: "dari.stream_partial",
    protocol: "openai_chat",
  });
  expect(testState.usageCalls).toHaveLength(1);
  expect(testState.usageCalls[0]).toMatchObject({ body: { usage_estimated: true, output_tokens: 1 } });

  release();
  await Bun.sleep(0);
  expect(providerStreamClosed).toBe(true);
  expect(testState.ingestPayloads).toHaveLength(1);
});

test("client disconnect after the provider finishes still reports completed", async () => {
  let release: () => void = () => {};
  testState.streamEvents = () =>
    (async function* () {
      yield { type: "text_delta", contentIndex: 0, delta: "hello" };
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
  expect(testState.ingestPayloads).toHaveLength(1);
  const ingest = testState.ingestPayloads[0];
  expect(ingest.status).toBe("completed");
  expect(ingest.prefix_entry).not.toBeNull();
  expect((ingest.provider_call as Record<string, unknown>).usage).toMatchObject({ input_tokens: 4 });
});

test("streams that end without a done event report provider_error, not aborted", async () => {
  testState.streamEvents = () =>
    (async function* () {
      yield { type: "text_delta", contentIndex: 0, delta: "par" };
      // Iterator ends with no done event.
    })();

  const response = await postChat({ model: "dari/routing", stream: true, messages: [{ role: "user", content: "hello" }] });
  expect(response.status).toBe(200);
  const text = await response.text();
  await Bun.sleep(0);

  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0].status).toBe("provider_error");
  expect(testState.ingestPayloads[0].error_code).toBe("provider_execution_failed");
  expect(text).toContain('"code":"provider_execution_failed"');
  expect(text).not.toContain('"finish_reason":"stop"');
  expect(testState.usageCalls).toHaveLength(0);
});

test("chat stream rejects done without a terminal message", async () => {
  testState.streamEvents = () =>
    (async function* () {
      yield { type: "text_delta", contentIndex: 0, delta: "partial" };
      yield { type: "done" };
    })();

  const response = await postChat({ model: "dari/routing", stream: true, messages: [{ role: "user", content: "hello" }] });
  const text = await response.text();
  await Bun.sleep(0);

  expect(text).toContain('"code":"provider_execution_failed"');
  expect(text).not.toContain('"finish_reason":"stop"');
  expect(testState.ingestPayloads[0]).toMatchObject({ status: "provider_error", error_code: "provider_execution_failed" });
  expect(testState.ingestPayloads[0].prefix_entry).toBeNull();
  expect(testState.usageCalls).toHaveLength(0);
});

test("chat stream cannot recover from an error event with a later done event", async () => {
  testState.streamEvents = () =>
    (async function* () {
      yield { type: "text_delta", contentIndex: 0, delta: "partial" };
      yield { type: "error", errorMessage: "provider failed" };
      yield {
        type: "done",
        message: {
          stopReason: "stop",
          responseId: "resp_should_not_bill",
          usage: { input: 8, output: 2, totalTokens: 10, cost: { total: 0.001 } },
          content: [{ type: "text", text: "should not complete" }],
        },
      };
    })();

  const response = await postChat({ model: "dari/routing", stream: true, messages: [{ role: "user", content: "hello" }] });
  const text = await response.text();
  await Bun.sleep(0);

  expect(text).toContain('"code":"provider_execution_failed"');
  expect(text).not.toContain('"finish_reason":"stop"');
  expect(testState.ingestPayloads[0]).toMatchObject({ status: "provider_error", error_code: "provider_execution_failed" });
  expect(testState.ingestPayloads[0].prefix_entry).toBeNull();
  expect(testState.usageCalls).toHaveLength(0);
});

test("provider errors mid-stream report provider_error", async () => {
  testState.streamEvents = () =>
    (async function* () {
      yield { type: "text_delta", contentIndex: 0, delta: "par" };
      yield {
        type: "error",
        error: {
          stopReason: "error",
          errorMessage: "503 provider overloaded sk-streamsecret9876",
          usage: { input: 3, output: 0, totalTokens: 3 },
          content: [],
        },
      };
    })();

  const response = await postChat({ model: "dari/routing", stream: true, messages: [{ role: "user", content: "hello" }] });
  expect(response.status).toBe(200);
  const text = await response.text();
  await Bun.sleep(0);

  expect(text).toContain("503 provider overloaded sk-…");
  expect(text).not.toContain("sk-streamsecret");
  expect(testState.ingestPayloads).toHaveLength(1);
  const ingest = testState.ingestPayloads[0];
  expect(ingest.status).toBe("provider_error");
  expect(ingest.error_code).toBe("provider_execution_failed");
  expect(String(ingest.error_message)).toContain("sk-…");
  expect(String(ingest.error_message)).not.toContain("sk-streamsecret");
  expect(ingest.prefix_entry).toBeNull();
  expect(ingest.provider_call).toMatchObject({
    stop_reason: "error",
    usage: { input_tokens: 3, output_tokens: 0, total_tokens: 3 },
  });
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
  expect(testState.ingestPayloads).toHaveLength(1);
  const ingest = testState.ingestPayloads[0];
  expect(ingest.status).toBe("provider_error");
  expect(String(ingest.error_message)).toContain("sk-…");
  expect(String(ingest.error_message)).not.toContain("sk-verysecretkey");
});

test("managed-key API requests bill usage to the organization", async () => {
  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });

  expect(response.status).toBe(200);
  expect(testState.usageCalls).toHaveLength(1);
  expect(testState.usageCalls[0].token).toBe("internal-token");
  expect(testState.usageCalls[0].body).toMatchObject({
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
  expect(testState.usageCalls).toHaveLength(0);
});

test("managed-key API requests are rejected when credits are exhausted, before the selector runs", async () => {
  globalThis.fetch = routerFetchMock({
    resolveResponse: { ...routerBase, credit_exhausted: true, evals: [] },
  });

  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });

  expect(response.status).toBe(402);
  const body = await response.json();
  expect(body.error.code).toBe("credit_exhausted");
  expect(testState.usageCalls).toHaveLength(0);
  expect(testState.providerCalls).toHaveLength(0);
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
  expect(testState.usageCalls).toHaveLength(0);
  expect(testState.providerCalls.at(-1)).toMatchObject({ model: "openai/gpt-4.1-mini", apiKey: "sk-user-openai" });
});

test("errored streams are not billed", async () => {
  testState.streamEvents = () =>
    (async function* () {
      yield { type: "text_delta", contentIndex: 0, delta: "par" };
      yield { type: "done", message: { stopReason: "error", responseId: "resp_err_1", usage: { input: 8, output: 1, cost: { total: 0.001 } } } };
    })();

  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }], stream: true });

  expect(response.status).toBe(200);
  await response.text();
  await Bun.sleep(0);
  expect(testState.usageCalls).toHaveLength(0);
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
  testState.streamEvents = () =>
    (async function* () {
      yield { type: "text_delta", contentIndex: 0, delta: "hi" };
      yield doneEvent;
      yield doneEvent;
    })();

  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }], stream: true });

  expect(response.status).toBe(200);
  await response.text();
  await Bun.sleep(0);
  expect(testState.usageCalls).toHaveLength(1);
  expect(testState.usageCalls[0].body.provider_request_id).toBe("resp_dup_1");
});

test("streaming managed-key API requests bill usage after the stream completes", async () => {
  testState.streamEvents = () =>
    (async function* () {
      yield { type: "text_delta", contentIndex: 0, delta: "hel" };
      yield { type: "text_delta", contentIndex: 0, delta: "lo" };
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
  expect(testState.usageCalls).toHaveLength(1);
  expect(testState.usageCalls[0].body).toMatchObject({
    organization_id: "org_1",
    provider_request_id: "resp_stream_1",
    input_tokens: 8,
    output_tokens: 3,
    total_cost_usd: "0.0011",
  });
});
