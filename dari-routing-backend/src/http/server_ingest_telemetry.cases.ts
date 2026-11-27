import { expect, test } from "bun:test";

import {
  chatPrefixEvidence,
  DEFAULT_SELECTOR_MODEL,
  interactionMessageText,
  postChat,
  postResponses,
  routerBase,
  routerFetchMock,
  testModelConfig,
  testState,
} from "./server_test_fixture";

test("zdr reports carry content for the ingest boundary to scrub", async () => {
  testState.selectorNegotiatesLeases = true;
  const turn2 = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "next" },
    ],
  };
  const { chain, fingerprints: fps } = chatPrefixEvidence(turn2);
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      routing_strategy: "custom",
      custom_config: { rules: [{ when: "all requests", use: "openai/gpt-4.1-mini", thinking_level: "off" }] },
      zdr: true,
      prefix_hits: [
        {
          hash: chain[1],
          conversation_id: "c-zdr",
          model: "openai/gpt-4.1-mini",
          reasoning_bucket: "off",
          message_depth: 2,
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
  const ingest = testState.ingestPayloads[0];
  // ZDR scrubbing is centralized at the control plane's ingest boundary:
  // the report carries content and the flag; the server drops content at
  // write time. Stored values (like a pre-ZDR reason) serve as-is.
  expect(ingest.zdr).toBe(true);
  expect(ingest.client_request_json).not.toBeNull();
  expect(ingest.request_metadata).toEqual({
    schema_version: 1,
    item_counts: {
      total: 3,
      message: 3,
      reasoning: 0,
      tool_call: 0,
      tool_result: 0,
      hosted_tool_call: 0,
      hosted_tool_result: 0,
    },
    message_role_counts: {
      system: 0,
      developer: 0,
      user: 2,
      assistant: 1,
    },
    tool_call_counts: {
      function: 0,
      custom: 0,
      hosted: 0,
    },
    declared_tool_counts: {
      total: 0,
      function: 0,
      custom: 0,
      hosted: 0,
    },
    item_content_modality_counts: {
      text: 3,
      image: 0,
    },
    continuation_state_counts: {
      total: 0,
      openai_reasoning: 0,
      anthropic_thinking: 0,
      anthropic_redacted_thinking: 0,
      google_thought_signatures: 0,
    },
    instructions_present: false,
    reasoning_history_present: false,
    prompt_cache_key_present: false,
    user_present: false,
    controls: {},
  });
  expect(ingest.message_count).toBe(3);
  expect(ingest.has_tools).toBe(false);
  expect(ingest.request_kind).toBe("user_message");
  expect(ingest.prefix_entry).not.toBeNull();
  const selectorPayload = JSON.parse(interactionMessageText(testState.selectorRequests[0], 1));
  expect(selectorPayload.previous_decision).toEqual({
    model: "openai/gpt-4.1-mini",
    thinking_level: "off",
    reason: "user asked about their medical records",
  });
});

test("a private request keeps no content and stays out of the request log", async () => {
  globalThis.fetch = routerFetchMock({ resolveResponse: routerBase });
  const response = await postChat(
    { model: "dari/routing", messages: [{ role: "user", content: "a secret" }] },
    { "x-dari-private": "true" },
  );
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-private")).toBe("true");
  expect((await response.json()).dari_routing).toMatchObject({ private: true });
  expect(testState.ingestPayloads).toEqual([]);
  // Only its router fee is kept of it.
  expect(testState.privatePayloads).toHaveLength(1);
});

test("selector failures report selector_error without a provider call", async () => {
  process.env.DARI_ROUTING_SELECTOR_API_KEY = "";
  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });
  await Bun.sleep(0);

  expect(response.status).toBe(500);
  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0].status).toBe("selector_error");
  expect(testState.ingestPayloads[0].provider_call).toBeNull();
  expect(testState.ingestPayloads[0].prefix_entry).toBeNull();
});

test("malformed selector retries persist every rejected output and aggregate usage", async () => {
  testState.selectorResponse = {
    stopReason: "stop",
    usage: {
      input: 5,
      output: 1,
      totalTokens: 6,
      cost: { input: 0.0005, output: 0.0001, total: 0.0006 },
    },
    content: [{ type: "text", text: "not-json" }],
  };

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "hello" }],
  });
  await Bun.sleep(0);

  expect(response.status).toBe(502);
  expect((await response.json()).error.code).toBe("selector_invalid_json");
  expect(testState.selectorRequests).toHaveLength(2);
  expect(testState.ingestPayloads).toHaveLength(1);
  const ingest = testState.ingestPayloads[0];
  expect(ingest.status).toBe("selector_error");
  const selector = ingest.selector as Record<string, unknown>;
  expect(selector.usage).toMatchObject({
    input_tokens: 10,
    output_tokens: 2,
    total_tokens: 12,
  });
  expect(JSON.parse(String(selector.output_text))).toEqual({
    schema_version: 1,
    kind: "selector_output_attempts",
    attempts: [
      { outcome: "rejected", output_text: "not-json" },
      { outcome: "rejected", output_text: "not-json" },
    ],
  });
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
  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0].status).toBe("provider_error");
  expect(testState.ingestPayloads[0].error_code).toBe("missing_provider_key");
  expect(testState.ingestPayloads[0].selected_model).toBe("openai/gpt-4.1-mini");
});

test("switch-back touches the selected model's own hit and logs selector-visible evals", async () => {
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
  const { chain, fingerprints: fps } = chatPrefixEvidence(turn);
  const hit = (hash: string, model: string, depth: number) => ({
    hash,
    conversation_id: "c-sb",
    model,
    message_depth: depth,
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
  const ingest = testState.ingestPayloads[0];
  // The selected model's own (shallower) entry is the one whose provider
  // cache was read, so that is the touched hash — not the global deepest.
  expect(ingest.touched_prefix_hash).toBe(chain[1]);
  expect((ingest.selector as Record<string, unknown>).evals).toEqual([]);
});

// Regression for prod conversation fragmentation: a reply that carries
// reasoning must store a prefix entry that the next turn's resolve lookup
// actually contains, even though the client echoes the streamed reasoning
// text with different whitespace than the aggregated response body.
test("reasoning replies keep the conversation sticky across turns", async () => {
  testState.completionResponseOverride = {
    stopReason: "toolUse",
    timestamp: 1_700_000_000_000,
    responseId: "resp_reasoned_1",
    usage: { input: 6, output: 3, totalTokens: 9 },
    content: [
      { type: "thinking", thinking: "**Analyzing the failure**\n**Reproducing locally**" },
      { type: "toolCall", id: "call_sticky_1", name: "bash", arguments: { command: "bun test" } },
    ],
  };
  const turn1 = {
    model: "dari/routing",
    messages: [{ role: "user", content: "Fix the failing test." }],
    tools: [
      { type: "function", function: { name: "bash", parameters: { type: "object" } } },
    ],
  };
  const response1 = await postChat(turn1);
  await Bun.sleep(0);

  expect(response1.status).toBe(200);
  const body1 = await response1.json();
  const conversationId = body1.dari_routing.conversation_id;
  const prefixEntry = testState.ingestPayloads[0].prefix_entry as Record<string, unknown>;
  const storedHash = String(prefixEntry.prefix_hash);
  expect(storedHash).toBeTruthy();

  // The echo carries the streamed reasoning bytes: "\n\n" part separators and
  // a trailing "\n\n" that the aggregated response body does not have.
  const assistant1 = {
    ...body1.choices[0].message,
    reasoning_content: "**Analyzing the failure**\n\n**Reproducing locally**\n\n",
  };
  let turn2LookupContainedStoredHash = false;
  globalThis.fetch = routerFetchMock({
    resolveBodyCheck: (body) => {
      turn2LookupContainedStoredHash = (body.prefix_hashes as string[]).includes(storedHash);
    },
    resolveResponse: {
      ...routerBase,
      evals: [],
      prefix_hits: [
        {
          hash: storedHash,
          conversation_id: conversationId,
          model: "openai/gpt-4.1-mini",
          message_depth: prefixEntry.message_depth,
          prompt_tokens: 2000,
          input_tokens: 0,
          cache_read_tokens: 1500,
          cache_write_tokens: 500,
          tool_choice_fp: prefixEntry.tool_choice_fp,
          response_format_fp: prefixEntry.response_format_fp,
          reasoning_bucket: "off",
          reason: "fast",
          updated_at: new Date().toISOString(),
        },
      ],
    },
  });
  const response2 = await postChat({
    ...turn1,
    messages: [
      ...turn1.messages,
      assistant1,
      { role: "tool", tool_call_id: "call_sticky_1", content: "1 pass" },
    ],
  });
  await Bun.sleep(0);

  expect(response2.status).toBe(200);
  expect(turn2LookupContainedStoredHash).toBe(true);
  expect(response2.headers.get("x-dari-conversation-id")).toBe(conversationId);
  expect(testState.ingestPayloads[1].conversation_id).toBe(conversationId);
});

// Identity outlives cache warmth: a hit past the ~5-minute provider-cache
// window (resolve now returns entries up to the conversation lookback) must
// reuse the conversation id and previous decision while every candidate is
// estimated cold and no freshness touch is issued.
test("stale prefix hits reuse the conversation without claiming warmth", async () => {
  testState.selectorNegotiatesLeases = true;
  const turn2 = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "back after a pause" },
    ],
  };
  const { chain, fingerprints: fps } = chatPrefixEvidence(turn2);
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      routing_strategy: "custom",
      custom_config: { rules: [{ when: "all requests", use: "openai/gpt-4.1-mini", thinking_level: "off" }] },
      prefix_hits: [
        {
          hash: chain[1],
          conversation_id: "c-stale",
          model: "openai/gpt-4.1-mini",
          message_depth: 2,
          prompt_tokens: 2000,
          input_tokens: 0,
          cache_read_tokens: 1500,
          cache_write_tokens: 500,
          tool_choice_fp: fps.tool_choice_fp,
          response_format_fp: fps.response_format_fp,
          reasoning_bucket: "off",
          reason: "stale but same conversation",
          updated_at: new Date(Date.now() - 10 * 60 * 1000).toISOString(),
        },
      ],
    },
  });

  const response = await postChat(turn2);
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-conversation-id")).toBe("c-stale");

  const selectorPayload = JSON.parse(interactionMessageText(testState.selectorRequests[0], 1));
  expect(selectorPayload.previous_decision).toEqual({
    model: "openai/gpt-4.1-mini",
    thinking_level: "off",
    reason: "stale but same conversation",
  });
  for (const estimate of selectorPayload.cost_estimates as Array<Record<string, unknown>>) {
    expect(estimate.warm_tokens).toBe(0);
  }

  const ingest = testState.ingestPayloads[0];
  expect(ingest.conversation_id).toBe("c-stale");
  expect(ingest.prefix_match_depth).toBe(2);
  expect(ingest.touched_prefix_hash).toBeNull();
});

// An echo-mutating client misses every strict hash; the loose tier still
// names the conversation, and warmth correctly stays cold.
test("loose-tier hits reuse the conversation when strict chains miss", async () => {
  const { chatCompletionsToInteraction } = await import("@mupt-ai/dari-gateway/protocol/input/chat_completions");
  const { interactionLooseChain } = await import("@mupt-ai/dari-gateway/context/interaction_fingerprint");
  const turn2 = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "continue please" },
    ],
  };
  const looseChain = interactionLooseChain(
    "rtr_managed",
    chatCompletionsToInteraction(turn2 as never),
  );
  const { fingerprints: fps } = chatPrefixEvidence(turn2);
  turn2.messages.push(...Array.from({ length: 9 }, () => ({ role: "assistant", content: "pad" })));
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      prefix_hits: [
        {
          hash: "strict-hash-the-echo-mutation-broke",
          loose_hash: looseChain[1],
          conversation_id: "c-loose",
          model: "openai/gpt-4.1-mini",
          message_depth: 2,
          prompt_tokens: 2000,
          input_tokens: 0,
          cache_read_tokens: 1500,
          cache_write_tokens: 500,
          tool_choice_fp: fps.tool_choice_fp,
          response_format_fp: fps.response_format_fp,
          reasoning_bucket: "off",
          reason: "same conversation, mutated echo",
          updated_at: new Date().toISOString(),
        },
      ],
    },
  });

  const response = await postChat(turn2);
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-conversation-id")).toBe("c-loose");

  const selectorPayload = JSON.parse(interactionMessageText(testState.selectorRequests[0], 1));
  for (const estimate of selectorPayload.cost_estimates as Array<Record<string, unknown>>) {
    expect(estimate.warm_tokens).toBe(0);
  }
  expect(testState.ingestPayloads[0].conversation_id).toBe("c-loose");
});

// The fast prefix-state write is the split-ingest half of the race fix: the
// entry (both hash tiers) posts on its own endpoint, and the response is not
// released until that write settles, so an immediate continuation resolves it.
test("completed turns post prefix state before the response is released", async () => {
  testState.prefixStateDelayMs = 100;
  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "hello" }],
  });

  expect(response.status).toBe(200);
  await response.json();
  // The non-stream response resolves only after the barrier: the delayed
  // fast write must already be recorded, no sleep required.
  expect(testState.prefixStatePayloads).toHaveLength(1);
  const state = testState.prefixStatePayloads[0];
  expect(state.organization_id).toBe("org_1");
  expect(state.router_id).toBe("rtr_managed");
  expect(state.zdr).toBe(false);
  expect(typeof state.received_at).toBe("string");
  const entry = state.prefix_entry as Record<string, unknown>;
  expect(entry.conversation_id).toBe(response.headers.get("x-dari-conversation-id"));
  expect(typeof entry.prefix_hash).toBe("string");
  expect(typeof entry.loose_prefix_hash).toBe("string");
  expect(entry.loose_prefix_hash).not.toBe(entry.prefix_hash);

  await Bun.sleep(0);
  // The full report still carries the same entry as the fallback writer.
  const ingestEntry = testState.ingestPayloads[0].prefix_entry as Record<string, unknown>;
  expect(ingestEntry.prefix_hash).toBe(entry.prefix_hash);
  expect(ingestEntry.loose_prefix_hash).toBe(entry.loose_prefix_hash);
});

// Streaming turns hold [DONE]/EOF on the same barrier.
test("streamed turns hold the terminal marker until prefix state settles", async () => {
  testState.prefixStateDelayMs = 100;
  const response = await postChat({
    model: "dari/routing",
    stream: true,
    messages: [{ role: "user", content: "hello" }],
  });

  expect(response.status).toBe(200);
  const text = await response.text();
  expect(text).toContain("data: [DONE]");
  // The stream fully closed, so the barrier has provably released — the
  // delayed prefix-state write must already be visible.
  expect(testState.prefixStatePayloads).toHaveLength(1);
  const entry = testState.prefixStatePayloads[0].prefix_entry as Record<string, unknown>;
  expect(typeof entry.prefix_hash).toBe("string");
  expect(typeof entry.loose_prefix_hash).toBe("string");
});
