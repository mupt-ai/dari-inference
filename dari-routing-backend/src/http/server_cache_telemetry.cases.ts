import { expect, test } from "bun:test";

import {
  DEFAULT_SELECTOR_MODEL,
  postChat,
  postResponses,
  routerBase,
  routerFetchMock,
  testModelConfig,
  testState,
} from "./server_test_fixture";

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
  expect(testState.providerCalls).toHaveLength(2);
  expect(testState.providerCalls[0].sessionId).toBe(conversationId);
  expect(testState.providerCalls[1].sessionId).toBe(conversationId);

  expect(testState.ingestPayloads).toHaveLength(1);
  const ingest = testState.ingestPayloads[0];
  expect(ingest.status).toBe("completed");
  expect(ingest.organization_id).toBe("org_1");
  expect(ingest.router_id).toBe("rtr_managed");
  expect(ingest.api_key_id).toBe("oak_1");
  expect(ingest.attributed_user_id).toBe("usr_attributed");
  expect(ingest.source_protocol).toBe("openai_chat");
  expect(ingest.request_kind).toBe("user_message");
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

test("generates a unique durable request id and retains caller ids only for correlation", async () => {
  const callerId = "caller-reused-id";
  const first = await postChat(
    { model: "dari/routing", messages: [{ role: "user", content: "first" }] },
    { "X-Request-Id": callerId },
  );
  const second = await postChat(
    { model: "dari/routing", messages: [{ role: "user", content: "second" }] },
    { "X-Request-Id": callerId },
  );
  await Bun.sleep(0);

  expect(first.status).toBe(200);
  expect(second.status).toBe(200);
  const firstId = first.headers.get("x-request-id");
  const secondId = second.headers.get("x-request-id");
  expect(firstId).toBeTruthy();
  expect(secondId).toBeTruthy();
  expect(firstId).not.toBe(callerId);
  expect(secondId).not.toBe(callerId);
  expect(firstId).not.toBe(secondId);
  expect(testState.ingestPayloads).toHaveLength(2);
  expect(testState.ingestPayloads.map((payload) => payload.request_id)).toEqual([
    firstId,
    secondId,
  ]);
  expect(testState.ingestPayloads.map((payload) => payload.client_request_id)).toEqual([
    callerId,
    callerId,
  ]);
});

test("bounds caller correlation ids and classifies tool-result continuations", async () => {
  const response = await postChat(
    {
      model: "dari/routing",
      messages: [
        { role: "user", content: "run it" },
        {
          role: "assistant",
          content: null,
          tool_calls: [
            {
              id: "call_1",
              type: "function",
              function: { name: "shell", arguments: "{}" },
            },
          ],
        },
        { role: "tool", tool_call_id: "call_1", content: "done" },
      ],
    },
    { "X-Request-Id": `  ${"x".repeat(250)}  ` },
  );
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(testState.ingestPayloads[0]).toMatchObject({
    client_request_id: "x".repeat(200),
    source_protocol: "openai_chat",
    request_kind: "tool_continuation",
  });
});

test("reports model-emitted Chat Completions tool calls as structured events", async () => {
  testState.completionResponseOverride = {
    stopReason: "toolUse",
    timestamp: 1_700_000_000_000,
    responseId: "resp_tool_event",
    usage: { input: 4, output: 2, totalTokens: 6 },
    content: [
      {
        type: "toolCall",
        id: "call_read_1",
        name: "mcp__repo__read_file",
        arguments: { path: "README.md" },
      },
    ],
  };

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "read the repository" }],
    tools: [
      {
        type: "function",
        function: {
          name: "mcp__repo__read_file",
          description: "Read a repository file.",
          parameters: { type: "object" },
        },
      },
    ],
  });
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(testState.ingestPayloads[0].tool_skill_events).toEqual([
    {
      event_type: "tool_call",
      tool_call_id: "call_read_1",
      exchange_context_hash: expect.any(String),
      capability_id: "mcp__repo__read_file",
      observed_name: "mcp__repo__read_file",
      skill_version: null,
      evidence_source: "model_tool_call",
      ordinal: 0,
    },
  ]);
});

test("omits named tool events from ZDR telemetry", async () => {
  globalThis.fetch = routerFetchMock({
    resolveResponse: { ...routerBase, zdr: true },
  });
  testState.completionResponseOverride = {
    stopReason: "toolUse",
    timestamp: 1_700_000_000_000,
    responseId: "resp_zdr_tool_event",
    usage: { input: 4, output: 2, totalTokens: 6 },
    content: [
      {
        type: "toolCall",
        id: "call_sensitive_1",
        name: "send_customer_email",
        arguments: {},
      },
    ],
  };

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "send it" }],
    tools: [
      {
        type: "function",
        function: {
          name: "send_customer_email",
          parameters: { type: "object" },
        },
      },
    ],
  });
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(testState.ingestPayloads[0].tool_skill_events).toEqual([]);
});

test("warm legacy bucketless hit infers its only pair and reuses the conversation", async () => {
  const { optionsFingerprints, prefixChain } = await import("@dari/router-core");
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
      custom_config: { rules: [{ when: "all requests", use: "openai/gpt-4.1-mini", thinking_level: "off" }] },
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
          reasoning_bucket: null,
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

  const selectorPayload = JSON.parse(String((testState.selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content));
  expect(selectorPayload.previous_decision).toEqual({
    model: "openai/gpt-4.1-mini",
    thinking_level: "off",
    reason: "fast",
  });
  expect(selectorPayload.cost_estimates[0]).toMatchObject({
    model: "openai/gpt-4.1-mini",
    warm_tokens: 1920,
  });

  expect(testState.providerCalls[1].sessionId).toBe("c-abc");
  const ingest = testState.ingestPayloads[0];
  expect(ingest.prefix_match_depth).toBe(2);
  expect(ingest.touched_prefix_hash).toBe(chain[1]);
  const prefixEntry = ingest.prefix_entry as Record<string, unknown>;
  expect(prefixEntry.conversation_id).toBe("c-abc");
  expect(prefixEntry.message_depth).toBe(4);
  // The selector kept the warm off-level pair, so the new entry remains in
  // that pair's cache bucket.
  expect(prefixEntry.reasoning_bucket).toBe("off");
});

test("Responses warm-tail costing slices after the matched canonical item", async () => {
  const { openAIResponsesToInteraction } = await import("../protocol/input/openai_responses");
  const { interactionPrefixContext } = await import("../context/interaction_fingerprint");
  const model = "openai/gpt-4.1-mini";
  const payload = {
    model: "dari/routing",
    input: [
      {
        type: "message",
        role: "user",
        content: [{ type: "input_text", text: "Start." }],
      },
      {
        type: "reasoning",
        id: "rs_1",
        summary: [{ type: "summary_text", text: "Consider the answer." }],
      },
      {
        type: "message",
        role: "assistant",
        content: [{ type: "output_text", text: "Visible assistant text." }],
      },
      {
        type: "message",
        role: "user",
        content: [{ type: "input_text", text: "Follow up." }],
      },
    ],
  };
  const interaction = openAIResponsesToInteraction(payload);
  const prefix = interactionPrefixContext(
    "rtr_managed",
    interaction,
    new Map([[model, {
      provider: "openai",
      api: "openai-responses",
      model: "gpt-4.1-mini",
    }]]),
  );
  const chain = prefix.chainByModel.get(model) ?? [];
  const promptTokens = 2048;
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      routing_strategy: "custom",
      custom_config: { rules: [{ when: "all requests", use: model, thinking_level: "off" }] },
      model_thinking_levels: { [model]: ["off"] },
      model_prices: {
        [model]: { input: 1, output: 4, cached_input: 0.1, cache_write: 0 },
      },
      model_configs: {
        [model]: testModelConfig(model, {
          input: 1,
          output: 4,
          cached_input: 0.1,
          cache_write: 0,
        }, ["off"]),
      },
      prefix_hits: [{
        hash: chain[1],
        conversation_id: "c-responses-tail",
        model,
        message_depth: 2,
        block_depth: 1,
        prompt_tokens: promptTokens,
        input_tokens: 0,
        cache_read_tokens: promptTokens,
        cache_write_tokens: 0,
        tool_choice_fp: prefix.fingerprints.tool_choice_fp,
        response_format_fp: prefix.fingerprints.response_format_fp,
        reasoning_bucket: "off",
        reason: "warm Responses prefix",
        updated_at: new Date().toISOString(),
      }],
      evals: [],
    },
  });

  const response = await postResponses(payload);
  expect(response.status).toBe(200);
  const selectorPayload = JSON.parse(String(
    (testState.selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content,
  ));
  const expectedTail = [
    {
      role: "assistant",
      content: [{ type: "text", text: "Visible assistant text." }],
    },
    {
      role: "user",
      content: [{ type: "text", text: "Follow up." }],
    },
  ];
  const expectedTailTokens = Math.ceil(JSON.stringify(expectedTail).length / 4);
  expect(selectorPayload.cost_estimates[0]).toMatchObject({
    model,
    warm_tokens: promptTokens,
    est_prompt_tokens: promptTokens + expectedTailTokens,
  });
});

test("completed cache miss does not refresh a touched prefix hash", async () => {
  const { optionsFingerprints, prefixChain } = await import("@dari/router-core");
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
  testState.providerUsageOverride = {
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
  const ingest = testState.ingestPayloads[0];
  expect(ingest.prefix_match_depth).toBe(2);
  expect(ingest.prefix_warm_tokens).toBe(1920);
  expect(ingest.touched_prefix_hash).toBeNull();
  expect((ingest.prefix_entry as Record<string, unknown>).cache_read_tokens).toBe(0);
});

test("selector prompt receives fixed-turn estimates for openai anthropic fireworks switch history", async () => {
  const { optionsFingerprints, prefixChain } = await import("@dari/router-core");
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
  turn.messages.push(...Array.from({ length: 7 }, () => ({ role: "assistant", content: "pad" })));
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
    reasoning_bucket: "medium",
    reason: `prior ${model}`,
    updated_at: new Date().toISOString(),
  });
  testState.selectorResponse = {
    stopReason: "stop",
    content: [{ type: "text", text: JSON.stringify({ selected_model: "fireworks/zai-org/GLM-5.2", reasoning_effort: "medium", reason: "best fit" }) }],
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: candidates,
      model_thinking_levels: Object.fromEntries(
        candidates.map((model) => [model, ["medium"]]),
      ),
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
      model_configs: {
        "openai/gpt-5.2": testModelConfig("openai/gpt-5.2", {
          input: 1.75,
          output: 14,
          cached_input: 0.175,
          cache_write: 0,
        }),
        "anthropic/claude-sonnet-4-6": testModelConfig("anthropic/claude-sonnet-4-6", {
          input: 3,
          output: 15,
          cached_input: 0.3,
          cache_write: 3.75,
        }),
        "fireworks/zai-org/GLM-5.2": testModelConfig("fireworks/zai-org/GLM-5.2", {
          input: 1.4,
          output: 4.4,
          cached_input: 0.14,
          cache_write: 0,
        }),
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
  expect(testState.providerCalls[0]).toMatchObject({ model: DEFAULT_SELECTOR_MODEL, apiKey: "sk-selector" });
  expect(testState.providerCalls[1]).toMatchObject({ model: "fireworks/zai-org/GLM-5.2", apiKey: "sk-fireworks" });

  const selectorMessages = testState.selectorRequests[0].messages as Array<Record<string, unknown>>;
  expect(String(selectorMessages[0].content)).toContain("fixed_turn_cost_estimate.projections");
  const selectorPayload = JSON.parse(String(selectorMessages[1].content));
  expect(selectorPayload.candidate_pairs).toEqual(
    candidates.map((model) => ({ model, thinking_level: "medium" })),
  );
  expect(selectorPayload.previous_decision).toEqual({
    model: "fireworks/zai-org/GLM-5.2",
    thinking_level: "medium",
    reason: "prior fireworks/zai-org/GLM-5.2",
  });

  const newTailTokens = (depth: number) => Math.ceil(JSON.stringify(turn.messages.slice(depth)).length / 4);
  const byModel = new Map(
    (selectorPayload.cost_estimates as Array<Record<string, unknown>>).map((item) => [item.model, item])
  );
  expect(byModel.get("openai/gpt-5.2")).toMatchObject({
    warm_tokens: 2048,
    est_prompt_tokens: 2048 + newTailTokens(2),
    fixed_turn_cost_estimate: {
      output_tokens_per_turn: 2500,
      assumed_reasoning_effort: "medium",
    },
  });
  expect(byModel.get("anthropic/claude-sonnet-4-6")).toMatchObject({
    warm_tokens: 5000,
    est_prompt_tokens: 5000 + newTailTokens(4),
    fixed_turn_cost_estimate: {
      output_tokens_per_turn: 2500,
      assumed_reasoning_effort: "medium",
    },
  });
  expect(byModel.get("fireworks/zai-org/GLM-5.2")).toMatchObject({
    warm_tokens: 1200,
    est_prompt_tokens: 1200 + newTailTokens(6),
    fixed_turn_cost_estimate: {
      output_tokens_per_turn: 2500,
      assumed_reasoning_effort: "medium",
    },
  });
  for (const estimate of byModel.values()) {
    const fixed = estimate.fixed_turn_cost_estimate as {
      projections: Array<{ projected_turns: number; total_cost_usd: number }>;
    };
    expect(fixed.projections.map((projection) => projection.projected_turns)).toEqual([
      1, 10, 100,
    ]);
    for (const projection of fixed.projections) {
      expect(projection.total_cost_usd).toBeGreaterThan(0);
    }
  }
});

test("warm incumbent prunes fake-cheap cold switches from the selector and audits them", async () => {
  const { optionsFingerprints, prefixChain } = await import("@dari/router-core");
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
  turn2.messages.push(...Array.from({ length: 9 }, () => ({ role: "assistant", content: "pad" })));
  testState.selectorResponse = {
    stopReason: "stop",
    content: [{ type: "text", text: JSON.stringify({ selected_model: incumbent, reasoning_effort: "medium", reason: "stay warm" }) }],
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: [incumbent, fakeCheap],
      model_thinking_levels: {
        [incumbent]: ["medium"],
        [fakeCheap]: ["medium"],
      },
      provider_keys: { openai: "sk-managed-openai" },
      provider_key_sources: { openai: "managed" },
      model_prices: {
        [incumbent]: { input: 1.75, output: 14, cached_input: 0.175, cache_write: 0 },
        [fakeCheap]: { input: 1.6, output: 13, cached_input: 0.16, cache_write: 0 },
      },
      model_configs: {
        [incumbent]: testModelConfig(incumbent, {
          input: 1.75,
          output: 14,
          cached_input: 0.175,
          cache_write: 0,
        }),
        [fakeCheap]: testModelConfig(fakeCheap, {
          input: 1.6,
          output: 13,
          cached_input: 0.16,
          cache_write: 0,
        }),
      },
      prefix_hits: [
        {
          hash: chain[1],
          conversation_id: "c-pruned",
          model: incumbent,
          reasoning_bucket: "medium",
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
  const selectorUserContent = String((testState.selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content);
  expect(selectorUserContent).not.toContain("gpt-5.2-lite");
  const selectorPayload = JSON.parse(selectorUserContent);
  expect(selectorPayload.candidate_pairs).toEqual([
    { model: incumbent, thinking_level: "medium" },
  ]);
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
      scores: [
        {
          model_id: incumbent,
          thinking_level: "medium",
          score: 71,
          rank: 2,
          rank_total: 2,
          z_score: -1,
          notes: null,
        },
      ],
    },
  ]);
  expect(selectorPayload.previous_decision).toEqual({
    model: incumbent,
    thinking_level: "medium",
    reason: "prior turn",
  });

  // ...but the removal is fully audited in decision_details.
  expect(testState.ingestPayloads).toHaveLength(1);
  const details = testState.ingestPayloads[0].decision_details as Record<string, unknown>;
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
  const selectorIngest = testState.ingestPayloads[0].selector as Record<string, unknown>;
  expect((selectorIngest.cost_estimates as Array<Record<string, unknown>>).map((item) => item.model)).toEqual([
    incumbent,
  ]);
});

test("warm 1M-token Fable incumbent still allows switching to cold GLM when fixed-turn savings clear threshold", async () => {
  const { optionsFingerprints, prefixChain } = await import("@dari/router-core");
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
  turn2.messages.push(...Array.from({ length: 9 }, () => ({ role: "assistant", content: "pad" })));
  testState.modelMetadataById = {
    ...testState.modelMetadataById,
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
  testState.selectorResponse = {
    stopReason: "stop",
    content: [{ type: "text", text: JSON.stringify({ selected_model: coldSwitch, reasoning_effort: "medium", reason: "glm is cheaper enough" }) }],
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: [incumbent, coldSwitch],
      model_thinking_levels: {
        [incumbent]: ["medium"],
        [coldSwitch]: ["medium"],
      },
      provider_keys: { anthropic: "sk-anthropic", fireworks: "sk-fireworks" },
      provider_key_sources: { anthropic: "user", fireworks: "user" },
      model_prices: {
        [incumbent]: { input: 10, output: 50, cached_input: 1, cache_write: 12.5 },
        [coldSwitch]: { input: 1.4, output: 4.4, cached_input: 0.14, cache_write: 0 },
      },
      model_configs: {
        [incumbent]: testModelConfig(
          incumbent,
          { input: 10, output: 50, cached_input: 1, cache_write: 12.5 },
          ["medium", "high", "xhigh"],
        ),
        [coldSwitch]: testModelConfig(
          coldSwitch,
          { input: 1.4, output: 4.4, cached_input: 0.14, cache_write: 0 },
          ["off", "low", "medium", "high"],
        ),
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
  expect(testState.providerCalls[1]).toMatchObject({ model: coldSwitch, apiKey: "sk-fireworks" });

  const selectorPayload = JSON.parse(
    String((testState.selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content)
  );
  expect(selectorPayload.candidate_pairs).toEqual([
    { model: incumbent, thinking_level: "medium" },
    { model: coldSwitch, thinking_level: "medium" },
  ]);
  expect(selectorPayload.previous_decision).toEqual({
    model: incumbent,
    thinking_level: "medium",
    reason: "prior Fable turn",
  });

  const byModel = new Map(
    (selectorPayload.cost_estimates as Array<Record<string, unknown>>).map((item) => [item.model, item])
  );
  const incumbentEstimate = byModel.get(incumbent) as Record<string, unknown>;
  const switchEstimate = byModel.get(coldSwitch) as Record<string, unknown>;
  expect(incumbentEstimate).toMatchObject({ warm_tokens: 1_000_000 });
  expect(switchEstimate).toMatchObject({ warm_tokens: 0 });
  // Pruning compares at the ten-turn horizon, so the savings threshold does too.
  const incumbentFixed = tenTurnCostUsd(incumbentEstimate);
  const switchFixed = tenTurnCostUsd(switchEstimate);
  expect(switchFixed).toBeLessThan(incumbentFixed * 0.9);

  const details = testState.ingestPayloads[0].decision_details as Record<string, unknown>;
  const pruning = details.candidate_pruning as Record<string, unknown>;
  expect(pruning).toMatchObject({
    min_switch_savings_ratio: 0.1,
    incumbent_model: incumbent,
    skip_reason: null,
    pruned_candidates: [],
  });
});

test("zdr routers report metadata but never content", async () => {
  const { optionsFingerprints, prefixChain } = await import("@dari/router-core");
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
  const ingest = testState.ingestPayloads[0];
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
    String((testState.selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content),
  );
  expect(selectorPayload.previous_decision).toEqual({
    model: "openai/gpt-4.1-mini",
    thinking_level: "off",
    reason: "",
  });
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
  const { optionsFingerprints, prefixChain } = await import("@dari/router-core");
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
          block_depth: prefixEntry.block_depth,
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
  const { optionsFingerprints, prefixChain } = await import("@dari/router-core");
  const turn2 = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "back after a pause" },
    ],
  };
  const chain = prefixChain("rtr_managed", turn2);
  const fps = optionsFingerprints(turn2);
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

  const selectorPayload = JSON.parse(String((testState.selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content));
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
  const { optionsFingerprints } = await import("@dari/router-core");
  const { chatCompletionsToInteraction } = await import("../protocol/input/chat_completions");
  const { interactionLooseChain } = await import("../context/interaction_fingerprint");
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
  const fps = optionsFingerprints(turn2);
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

  const selectorPayload = JSON.parse(String((testState.selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content));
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

function tenTurnCostUsd(estimate: Record<string, unknown>): number {
  const fixed = estimate.fixed_turn_cost_estimate as {
    projections: Array<{ projected_turns: number; total_cost_usd: number }>;
  };
  const projection = fixed.projections.find((entry) => entry.projected_turns === 10);
  if (projection === undefined) throw new Error("missing ten-turn cost projection");
  return projection.total_cost_usd;
}
