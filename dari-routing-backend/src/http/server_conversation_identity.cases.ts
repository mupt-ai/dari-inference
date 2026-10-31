import { expect, test } from "bun:test";

import { drainBackgroundTelemetry } from "@mupt-ai/dari-gateway/telemetry/background";
import {
  interactionMessageText,
  postChat,
  postResponses,
  routerBase,
  routerFetchMock,
  testState,
  testModelConfig,
} from "./server_test_fixture";

const CODEX_HEADERS = {
  "thread-id": "019f930c-ba2d-7882-8dda-db915556b698",
  "session-id": "019f930c-ba2d-7882-8dda-db915556b698",
  "x-codex-turn-metadata": JSON.stringify({
    thread_id: "019f930c-ba2d-7882-8dda-db915556b698",
  }),
};
const CODEX_FORK_THREAD_ID = "019f930c-ba2d-7882-8dda-db915556b699";
const PI_SESSION_ID = "019fa509-bb20-78f3-8a4b-10d77a30dbab";
const PI_OTHER_SESSION_ID = "019fa50a-4f61-70b8-9c2e-6b1f0a3d5c47";

test("Codex thread identity separates divergent transcript prefixes without changing cache affinity", async () => {
  const first = await postResponses({
    model: "dari/routing",
    input: "first turn",
    prompt_cache_key: "codex-cache-key",
  }, CODEX_HEADERS);
  const second = await postResponses({
    model: "dari/routing",
    input: "different full-context turn",
    prompt_cache_key: "codex-cache-key",
  }, {
    ...CODEX_HEADERS,
    "session-id": "different-session-does-not-override-thread",
  });

  expect(first.status).toBe(200);
  expect(second.status).toBe(200);
  await drainBackgroundTelemetry();
  const firstBody = await first.json();
  const secondBody = await second.json();
  expect(firstBody.dari_routing.conversation_id).not.toBe(
    secondBody.dari_routing.conversation_id,
  );
  expect(firstBody.dari_routing.conversation_id).toMatch(
    /^hconv_[0-9a-f]{58}$/,
  );
  expect(firstBody.dari_routing.conversation_id).not.toContain(
    CODEX_HEADERS["thread-id"],
  );
  expect(testState.providerCalls.at(-1)?.sessionId).toBe("codex-cache-key");
  expect(testState.titleEligibilityRequests).toEqual([
    { requestId: "rreq_test", trigger: "user_turn" },
    { requestId: "rreq_test", trigger: "user_turn" },
  ]);
});

test("Codex phase-1 memory jobs bypass task routing and never share lease state", async () => {
  globalThis.fetch = routerFetchMock({ resolveResponse: {
    ...routerBase,
    model_prices: { "openai/gpt-4.1-mini": { input: 1, output: 2 } },
    model_configs: { "openai/gpt-4.1-mini": testModelConfig("openai/gpt-4.1-mini", { input: 1, output: 2 }) },
  } });
  const memoryMetadata = JSON.stringify({
    request_kind: "memory",
    thread_source: "memory_consolidation",
  });
  const request = {
    model: "dari/routing",
    input: "Extract memory from an older rollout",
    client_metadata: {
      "x-codex-turn-metadata": memoryMetadata,
      thread_id: CODEX_HEADERS["thread-id"],
    },
  };
  const headers = {
    "thread-id": CODEX_HEADERS["thread-id"],
    "x-codex-turn-metadata": memoryMetadata,
  };

  const [first, second] = await Promise.all([
    postResponses(request, headers),
    postResponses(request, headers),
  ]);
  const firstBody = await first.json();
  const secondBody = await second.json();
  await drainBackgroundTelemetry();

  expect(first.status).toBe(200);
  expect(second.status).toBe(200);
  expect(secondBody.dari_routing.conversation_id).toBe(firstBody.dari_routing.conversation_id);
  expect(testState.selectorRequests).toEqual([]);
  expect(testState.prefixStatePayloads).toEqual([]);
  expect(testState.ingestPayloads.map((payload) => payload.request_kind)).toEqual([
    "other",
    "other",
  ]);
  expect(testState.titleEligibilityRequests).toEqual([]);
});

test("Codex title context uses the final user item from each client turn", async () => {
  const response = await postResponses({
    model: "dari/routing",
    input: [
      {
        type: "message",
        role: "user",
        content: "Injected repository instructions",
        internal_chat_message_metadata_passthrough: { turn_id: "turn_1" },
      },
      {
        type: "message",
        role: "user",
        content: "Implement the first genuine task",
        internal_chat_message_metadata_passthrough: { turn_id: "turn_1" },
      },
      {
        type: "message",
        role: "assistant",
        content: "First reply",
        internal_chat_message_metadata_passthrough: { turn_id: "turn_1" },
      },
      {
        type: "message",
        role: "user",
        content: "Implement the latest genuine task",
        internal_chat_message_metadata_passthrough: { turn_id: "turn_2" },
      },
    ],
  }, CODEX_HEADERS);
  expect(response.status).toBe(200);
  await drainBackgroundTelemetry();

  const titlePrompt = JSON.stringify(testState.titleRequests[0]?.items ?? null);
  expect(titlePrompt).toContain("Implement the first genuine task");
  expect(titlePrompt).toContain("Implement the latest genuine task");
  expect(titlePrompt).not.toContain("Injected repository instructions");
  expect(testState.titleEligibilityRequests[0]).toEqual({
    requestId: "rreq_test",
    trigger: "user_turn",
  });
});

test("Codex turns without a cache key send a provider session id OpenAI accepts", async () => {
  const response = await postResponses({
    model: "dari/routing",
    input: "first turn",
  }, CODEX_HEADERS);

  expect(response.status).toBe(200);
  const body = await response.json();
  const sessionId = testState.providerCalls.at(-1)?.sessionId;
  expect(sessionId).toBe(body.dari_routing.conversation_id);
  // OpenAI rejects a prompt_cache_key longer than 64 characters, and Codex
  // sends thread metadata rather than a key, so the scoped conversation id has
  // to fit that budget on its own.
  expect(sessionId?.length).toBeLessThanOrEqual(64);
});

test("Codex fork threads remain separate even when their session id matches", async () => {
  const first = await postResponses(
    { model: "dari/routing", input: "shared history" },
    {
      "thread-id": CODEX_HEADERS["thread-id"],
      "session-id": "session-tree",
      "x-codex-turn-metadata": JSON.stringify({
        thread_id: CODEX_HEADERS["thread-id"],
      }),
    },
  );
  const fork = await postResponses(
    { model: "dari/routing", input: "shared history" },
    {
      "thread-id": CODEX_FORK_THREAD_ID,
      "session-id": "session-tree",
      "x-codex-turn-metadata": JSON.stringify({
        thread_id: CODEX_FORK_THREAD_ID,
      }),
    },
  );

  expect((await first.json()).dari_routing.conversation_id).not.toBe(
    (await fork.json()).dari_routing.conversation_id,
  );
});

test("Codex threads do not inherit routing continuity from matching foreign prefixes", async () => {
  const first = await postResponses({
    model: "dari/routing",
    input: [{
      type: "message",
      role: "user",
      content: [{ type: "input_text", text: "shared opening turn" }],
    }],
  }, CODEX_HEADERS);
  expect(first.status).toBe(200);
  await first.json();

  const stored = testState.prefixStatePayloads[0].prefix_entry as Record<string, unknown>;
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      evals: [],
      prefix_hits: [{
        hash: stored.prefix_hash,
        loose_hash: stored.loose_prefix_hash,
        conversation_id: stored.conversation_id,
        model: stored.model,
        next_model: stored.next_model,
        next_reasoning_effort: stored.next_reasoning_effort,
        message_depth: stored.message_depth,
        prompt_tokens: stored.prompt_tokens,
        input_tokens: stored.input_tokens,
        cache_read_tokens: stored.cache_read_tokens,
        cache_write_tokens: stored.cache_write_tokens,
        tool_choice_fp: stored.tool_choice_fp,
        response_format_fp: stored.response_format_fp,
        reasoning_bucket: stored.reasoning_bucket,
        reason: stored.reason,
        updated_at: new Date().toISOString(),
      }],
    },
  });

  const continuation = {
    model: "dari/routing",
    input: [
      {
        type: "message",
        role: "user",
        content: [{ type: "input_text", text: "shared opening turn" }],
      },
      {
        type: "message",
        role: "assistant",
        content: [{ type: "output_text", text: "hello" }],
      },
      ...Array.from({ length: 9 }, () => ({
        type: "message",
        role: "assistant",
        content: [{ type: "output_text", text: "padding" }],
      })),
      {
        type: "message",
        role: "user",
        content: [{ type: "input_text", text: "different thread continuation" }],
      },
    ],
  };
  const mockedFetch = globalThis.fetch;
  const resolvedConversationIds: unknown[] = [];
  globalThis.fetch = (async (...args: Parameters<typeof fetch>) => {
    const body = args[1]?.body;
    if (String(args[0]).endsWith("/resolve") && typeof body === "string") {
      const payload = JSON.parse(body);
      if (payload.conversation_id === stored.conversation_id) {
        resolvedConversationIds.push(payload.conversation_id);
      }
    }
    return mockedFetch(...args);
  }) as typeof fetch;
  const sameThread = await postResponses(continuation, CODEX_HEADERS);
  // Even a matching prefix must trigger trusted-conversation recovery.
  expect(resolvedConversationIds.length).toBeGreaterThan(0);
  globalThis.fetch = mockedFetch;
  expect(sameThread.status).toBe(200);
  expect((await sameThread.json()).dari_routing.conversation_id).toBe(
    stored.conversation_id,
  );
  const sameThreadSelector = testState.selectorRequests.at(-1);
  const sameThreadPayload = JSON.parse(
    sameThreadSelector ? interactionMessageText(sameThreadSelector, 1) : "",
  );
  expect(sameThreadPayload.previous_decision).not.toBeNull();
  expect(testState.ingestPayloads.at(-1)?.prefix_match_depth).not.toBeNull();

  const foreignThread = await postResponses(continuation, {
    "thread-id": CODEX_FORK_THREAD_ID,
    "x-codex-turn-metadata": JSON.stringify({
      thread_id: CODEX_FORK_THREAD_ID,
    }),
  });
  expect(foreignThread.status).toBe(200);
  expect((await foreignThread.json()).dari_routing.conversation_id).not.toBe(
    stored.conversation_id,
  );

  const selectorRequest = testState.selectorRequests.at(-1);
  const selectorPayload = JSON.parse(
    selectorRequest ? interactionMessageText(selectorRequest, 1) : "",
  );
  expect(selectorPayload.previous_decision).toBeNull();
  for (const estimate of selectorPayload.cost_estimates as Array<Record<string, unknown>>) {
    expect(estimate.warm_tokens).toBe(0);
  }
  expect(testState.ingestPayloads.at(-1)?.prefix_match_depth).toBeNull();
});

test("Codex rejects conflicting thread identity projections before routing", async () => {
  const response = await postResponses({
    model: "dari/routing",
    input: "hello",
    client_metadata: {
      "x-codex-turn-metadata": JSON.stringify({
        thread_id: CODEX_FORK_THREAD_ID,
      }),
      thread_id: CODEX_HEADERS["thread-id"],
    },
  }, CODEX_HEADERS);

  expect(response.status).toBe(400);
  expect(await response.json()).toMatchObject({
    error: {
      message: "Codex thread identity fields must agree.",
      type: "invalid_request_error",
      param: "thread-id",
    },
  });
  expect(testState.providerCalls).toHaveLength(0);
});

test("Chat Completions session affinity separates divergent transcript prefixes", async () => {
  const first = await postChat(
    { model: "dari/routing", messages: [{ role: "user", content: "first" }] },
    { "x-session-affinity": PI_SESSION_ID },
  );
  // A compacted harness turn shares no prefix with the turn before it, so
  // grouping here can only come from the client-supplied session id.
  const second = await postChat(
    {
      model: "dari/routing",
      messages: [{ role: "user", content: "unrelated post-compaction turn" }],
    },
    { "x-session-affinity": PI_SESSION_ID },
  );

  expect(first.status).toBe(200);
  expect(second.status).toBe(200);
  const firstBody = await first.json();
  const secondBody = await second.json();
  expect(firstBody.dari_routing.conversation_id).not.toBe(
    secondBody.dari_routing.conversation_id,
  );
  expect(firstBody.dari_routing.conversation_id).toMatch(
    /^hconv_[0-9a-f]{58}$/,
  );
  expect(firstBody.dari_routing.conversation_id).not.toContain(PI_SESSION_ID);
  const [firstIngest, secondIngest] = testState.ingestPayloads.slice(-2);
  expect(firstIngest?.conversation_id).not.toBe(secondIngest?.conversation_id);
  expect(firstIngest?.agent_session_id).toBe(secondIngest?.agent_session_id);
  expect(firstIngest?.agent_session_id).toMatch(/^hconv_[0-9a-f]{58}$/);
});

test("Pi main and compaction requests retain their class and session without sharing cache affinity", async () => {
  globalThis.fetch = routerFetchMock({ resolveResponse: {
    ...routerBase,
    model_prices: { "openai/gpt-4.1-mini": { input: 1, output: 2 } },
    model_configs: { "openai/gpt-4.1-mini": testModelConfig("openai/gpt-4.1-mini", { input: 1, output: 2 }, ["off"]) },
  } });
  for (const [kind, requestClass] of [["turn", "main"], ["compaction", "compaction"], ["future", "unknown"]] as const) {
    const response = await postChat({
      model: "dari/routing",
      messages: [{ role: "user", content: `Pi ${kind}` }],
    }, {
      "x-pi-session-id": PI_SESSION_ID,
      "x-pi-request-kind": kind,
      // Pi generates a fresh routing/cache id for each summarization call.
      "x-session-affinity": `cache-${kind}`,
    });
    expect(response.status).toBe(200);
    await response.json();
    await drainBackgroundTelemetry();
    expect(testState.ingestPayloads.at(-1)?.request_metadata).toMatchObject({
      agent_context: { requestClass },
    });
  }
  const reports = testState.ingestPayloads.slice(-3);
  expect(new Set(reports.map(report => report.agent_session_id)).size).toBe(1);
  expect(reports[0]?.agent_session_id).toMatch(/^hconv_[0-9a-f]{58}$/);
  // Only ordinary/unknown work enters task selection, not compaction.
  expect(testState.selectorRequests).toHaveLength(2);
});

test("Chat Completions prompt_cache_key separates divergent transcript prefixes", async () => {
  const promptCacheKey = "pi-prompt-cache-session";
  const first = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "first" }],
    prompt_cache_key: promptCacheKey,
  });
  const second = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "unrelated post-compaction turn" }],
    prompt_cache_key: promptCacheKey,
  });

  expect(first.status).toBe(200);
  expect(second.status).toBe(200);
  const firstBody = await first.json();
  const secondBody = await second.json();
  expect(firstBody.dari_routing.conversation_id).not.toBe(
    secondBody.dari_routing.conversation_id,
  );
  expect(firstBody.dari_routing.conversation_id).toMatch(
    /^hconv_[0-9a-f]{58}$/,
  );
  expect(firstBody.dari_routing.conversation_id).not.toContain(promptCacheKey);
  expect(testState.providerCalls.at(-1)?.sessionId).toBe(promptCacheKey);
});

test("Chat Completions session affinity overrides prompt_cache_key identity", async () => {
  const first = await postChat(
    {
      model: "dari/routing",
      messages: [{ role: "user", content: "shared" }],
      prompt_cache_key: "shared-cache-key",
    },
    { "x-session-affinity": PI_SESSION_ID },
  );
  const second = await postChat(
    {
      model: "dari/routing",
      messages: [{ role: "user", content: "shared" }],
      prompt_cache_key: "shared-cache-key",
    },
    { "x-session-affinity": PI_OTHER_SESSION_ID },
  );

  expect((await first.json()).dari_routing.conversation_id).not.toBe(
    (await second.json()).dari_routing.conversation_id,
  );
});

test("Chat Completions sessions stay separate across session ids", async () => {
  const first = await postChat(
    { model: "dari/routing", messages: [{ role: "user", content: "shared" }] },
    { "x-session-affinity": PI_SESSION_ID },
  );
  const second = await postChat(
    { model: "dari/routing", messages: [{ role: "user", content: "shared" }] },
    { "x-session-affinity": PI_OTHER_SESSION_ID },
  );

  expect((await first.json()).dari_routing.conversation_id).not.toBe(
    (await second.json()).dari_routing.conversation_id,
  );
});

test("OpenCode subagents stay in the parent session with their own conversation", async () => {
  const parent = "ses_eb7a49f2fffeivd9pUpHrYPxzQ";
  const child = "ses_eb7a2d11effe5Wq0kPz8mT1vAb";
  const main = await postChat(
    { model: "dari/routing", messages: [{ role: "user", content: "shared" }] },
    {
      "x-session-affinity": parent,
      "x-opencode-session-id": parent,
      "x-opencode-request-kind": "primary",
      "x-opencode-agent": "build",
    },
  );
  const subagent = await postChat(
    { model: "dari/routing", messages: [{ role: "user", content: "shared" }] },
    {
      "x-session-affinity": parent,
      "x-opencode-session-id": child,
      "x-opencode-parent-session-id": parent,
      "x-opencode-request-kind": "primary",
      "x-opencode-agent": "explore",
    },
  );

  expect(main.status).toBe(200);
  expect(subagent.status).toBe(200);
  expect((await main.json()).dari_routing.conversation_id).not.toBe(
    (await subagent.json()).dari_routing.conversation_id,
  );
  await drainBackgroundTelemetry();
  const [mainIngest, subagentIngest] = testState.ingestPayloads.slice(-2);
  expect(mainIngest?.agent_session_id).toBe(subagentIngest?.agent_session_id);
  expect(mainIngest?.request_metadata).toMatchObject({
    agent_context: { requestClass: "main", agentType: "build" },
  });
  expect(subagentIngest?.request_metadata).toMatchObject({
    agent_context: { requestClass: "subagent", agentId: child, parentAgentId: parent, agentType: "explore" },
  });
});

test("Chat Completions without session affinity keeps transcript grouping", async () => {
  const first = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "first" }],
  });
  const second = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "second" }],
  });

  const firstConversationId = (await first.json()).dari_routing.conversation_id;
  expect(firstConversationId).not.toMatch(/^hconv_/);
  expect(firstConversationId).not.toBe(
    (await second.json()).dari_routing.conversation_id,
  );
});

test("Chat Completions ignores Codex identity headers", async () => {
  const response = await postChat(
    { model: "dari/routing", messages: [{ role: "user", content: "first" }] },
    CODEX_HEADERS,
  );

  expect((await response.json()).dari_routing.conversation_id).not.toMatch(/^hconv_/);
});

test("generic Responses thread metadata does not override transcript grouping", async () => {
  const response = await postResponses(
    {
      model: "dari/routing",
      input: "first generic Responses turn",
      client_metadata: { thread_id: CODEX_HEADERS["thread-id"] },
    },
    { "thread-id": CODEX_HEADERS["thread-id"] },
  );

  expect((await response.json()).dari_routing.conversation_id).not.toMatch(/^hconv_/);
});
