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
import { promptMetrics } from "@mupt-ai/dari-gateway/context/provider_prompt_accounting";
import type { ProviderIdentity } from "@mupt-ai/dari-gateway/interaction/types";
import { chatCompletionsToInteraction } from "@mupt-ai/dari-gateway/protocol/input/chat_completions";

test("reports completed requests with a prefix entry and conversation id", async () => {
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      model_prices: {
        "openai/gpt-4.1-mini": { input: 1, cached_input: 0.1, output: 2 },
      },
      model_configs: {
        "openai/gpt-4.1-mini": testModelConfig("openai/gpt-4.1-mini", {
          input: 1,
          cached_input: 0.1,
          output: 2,
        }),
      },
    },
  });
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
  expect(ingest.client_request_format).toBe("interaction_request_v1");
  expect(JSON.parse(String(ingest.client_request_json))).toMatchObject({
    sourceProtocol: "openai_chat",
    items: [{ type: "message", role: "user" }],
  });
  expect(typeof ingest.client_response_json).toBe("string");
  const prefixEntry = ingest.prefix_entry as Record<string, unknown>;
  expect(prefixEntry.message_depth).toBe(2);
  expect(prefixEntry.lease_depth).toBe(1);
  expect(prefixEntry.provider_block_depth).toBe(1);
  expect(prefixEntry.model).toBe("openai/gpt-4.1-mini");
  expect(ingest.selected_provider).toBe("openai");
  expect(ingest.benchmark_model_id).toBe("openai/gpt-4.1-mini");
  expect(ingest.benchmark_estimator_version).toBe("sticky-cache-v2");
  expect(ingest.benchmark_replay_raw_cost_usd).toBe("0.000009");
  expect(ingest.benchmark_replay_cost_usd).toBe("0.000009");
  expect(ingest.benchmark_input_rate_usd_per_mtok).toBe("1");
  expect(ingest.benchmark_cached_input_rate_usd_per_mtok).toBe("0.1");
  expect(ingest.benchmark_cache_write_rate_usd_per_mtok).toBeNull();
  expect(ingest.benchmark_output_rate_usd_per_mtok).toBe("2");
  const selector = ingest.selector as Record<string, unknown>;
  expect(typeof selector.prompt_json).toBe("string");
  const providerCall = ingest.provider_call as Record<string, unknown>;
  expect(providerCall).toMatchObject({
    stop_reason: "stop",
    usage: {
      input_tokens: 4,
      cache_read_tokens: 1,
      output_tokens: 2,
      total_tokens: 7,
    },
  });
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
  expect(testState.ingestPayloads[0].provider_call).toMatchObject({
    stop_reason: "tool_use",
    usage: {
      input_tokens: 4,
      output_tokens: 2,
      total_tokens: 6,
    },
  });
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
  expect(testState.ingestPayloads[0].provider_call).toMatchObject({
    stop_reason: "tool_use",
    usage: { input_tokens: 4, output_tokens: 2, total_tokens: 6 },
  });
  expect(testState.ingestPayloads[0].tool_skill_events).toEqual([]);
});

test("reports canonical length stop reasons from completed output", async () => {
  testState.completionResponseOverride = {
    stopReason: "length",
    timestamp: 1_700_000_000_000,
    responseId: "resp_length",
    usage: { input: 6, output: 3, totalTokens: 9 },
    content: [{ type: "text", text: "truncated" }],
  };

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "write a long answer" }],
  });
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(testState.ingestPayloads[0].provider_call).toMatchObject({
    stop_reason: "length",
    usage: { input_tokens: 6, output_tokens: 3, total_tokens: 9 },
  });
});

test("warm legacy bucketless hit infers its only pair and reuses the conversation", async () => {
  testState.selectorNegotiatesLeases = true;
  const turn2 = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "next question" },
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

  const selectorPayload = JSON.parse(interactionMessageText(testState.selectorRequests[0], 1));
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
  testState.selectorNegotiatesLeases = true;
  const { openAIResponsesToInteraction } = await import("@mupt-ai/dari-gateway/protocol/input/openai_responses");
  const { interactionPrefixContext } = await import("@mupt-ai/dari-gateway/context/interaction_fingerprint");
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
        prompt_anchor_depth: 2,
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
  const selectorPayload = JSON.parse(interactionMessageText(testState.selectorRequests[0], 1));
  const target = {
    provider: "openai",
    api: "openai-responses",
    model: "gpt-4.1-mini",
  } satisfies ProviderIdentity;
  const anchorItemIndex = prefix.itemIndexByHashByModel
    .get(model)
    ?.get(chain[1] ?? "");
  if (anchorItemIndex === undefined) {
    throw new Error("expected a provider-visible prefix item");
  }
  const expectedTailTokens = Math.ceil(
    (
      promptMetrics(interaction, target).serializedChars
      - promptMetrics(
        {
          ...interaction,
          items: interaction.items.slice(0, anchorItemIndex + 1),
        },
        target,
      ).serializedChars
    ) / 4,
  );
  expect(selectorPayload.cost_estimates[0]).toMatchObject({
    model,
    warm_tokens: promptTokens,
    est_prompt_tokens: promptTokens + expectedTailTokens,
  });
});

test("completed cache miss does not refresh a touched prefix hash", async () => {
  const turn2 = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "next question" },
    ],
  };
  const { chain, fingerprints: fps } = chatPrefixEvidence(turn2);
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
  const candidates = ["openai/gpt-5.2", "anthropic/claude-sonnet-4-6", "zai-org/GLM-5.2"];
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
  const { chain, fingerprints: fps } = chatPrefixEvidence(turn);
  turn.messages.push(...Array.from({ length: 7 }, () => ({ role: "assistant", content: "pad" })));
  const prefixHit = (hash: string, model: string, depth: number, promptTokens: number) => ({
    hash,
    conversation_id: "c-three-provider",
    model,
    provider: model === "zai-org/GLM-5.2" ? "fireworks" : model.slice(0, model.indexOf("/")),
    message_depth: depth,
    provider_block_depth: depth,
    prompt_anchor_depth: depth,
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
    content: [{ type: "text", text: JSON.stringify({ selected_model: "zai-org/GLM-5.2", reasoning_effort: "medium", reason: "best fit" }) }],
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
        "zai-org/GLM-5.2": { input: 1.4, output: 4.4, cached_input: 0.14, cache_write: 0 },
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
        "zai-org/GLM-5.2": testModelConfig("zai-org/GLM-5.2", {
          input: 1.4,
          output: 4.4,
          cached_input: 0.14,
          cache_write: 0,
        }),
      },
      prefix_hits: [
        prefixHit(chain[1], "openai/gpt-5.2", 2, 2048),
        prefixHit(chain[3], "anthropic/claude-sonnet-4-6", 4, 5000),
        prefixHit(chain[5], "zai-org/GLM-5.2", 6, 1200),
      ],
      evals: [],
    },
  });

  const response = await postChat(turn);
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(testState.providerCalls[0]).toMatchObject({ model: DEFAULT_SELECTOR_MODEL, apiKey: "sk-selector" });
  expect(testState.providerCalls[1]).toMatchObject({ model: "zai-org/GLM-5.2", apiKey: "sk-fireworks" });

  expect(interactionMessageText(testState.selectorRequests[0], 0)).toContain(
    "fixed_turn_cost_estimate.projections",
  );
  const selectorPayload = JSON.parse(interactionMessageText(testState.selectorRequests[0], 1));
  expect(selectorPayload.candidate_pairs).toEqual(
    candidates.map((model) => ({ model, thinking_level: "medium" })),
  );
  expect(selectorPayload.previous_decision).toEqual({
    model: "zai-org/GLM-5.2",
    thinking_level: "medium",
    reason: "prior zai-org/GLM-5.2",
  });

  const interaction = chatCompletionsToInteraction(turn);
  const targetFor = (model: string): ProviderIdentity => {
    const separator = model.indexOf("/");
    const provider = model.slice(0, separator);
    return {
      provider,
      api: provider === "anthropic"
        ? "anthropic-messages"
        : "openai-completions",
      model: model.slice(separator + 1),
    };
  };
  const newTailTokens = (model: string, depth: number) => {
    const target = targetFor(model);
    return Math.ceil(
      (
        promptMetrics(interaction, target).serializedChars
        - promptMetrics(
          {
            ...interaction,
            items: interaction.items.slice(0, depth),
          },
          target,
        ).serializedChars
      ) / 4,
    );
  };
  const byModel = new Map(
    (selectorPayload.cost_estimates as Array<Record<string, unknown>>).map((item) => [item.model, item])
  );
  expect(byModel.get("openai/gpt-5.2")).toMatchObject({
    warm_tokens: 2048,
    est_prompt_tokens: 2048 + newTailTokens("openai/gpt-5.2", 2),
    fixed_turn_cost_estimate: {
      output_tokens_per_turn: 2500,
      assumed_reasoning_effort: "medium",
      cold_start_usd: expect.any(Number),
    },
  });
  expect(byModel.get("anthropic/claude-sonnet-4-6")).toMatchObject({
    warm_tokens: 5000,
    est_prompt_tokens:
      5000 + newTailTokens("anthropic/claude-sonnet-4-6", 4),
    fixed_turn_cost_estimate: {
      output_tokens_per_turn: 2500,
      assumed_reasoning_effort: "medium",
      cold_start_usd: expect.any(Number),
    },
  });
  expect(byModel.get("zai-org/GLM-5.2")).toMatchObject({
    warm_tokens: 1200,
    est_prompt_tokens:
      1200 + newTailTokens("zai-org/GLM-5.2", 6),
    fixed_turn_cost_estimate: {
      output_tokens_per_turn: 2500,
      assumed_reasoning_effort: "medium",
      cold_start_usd: expect.any(Number),
    },
  });
  for (const estimate of byModel.values()) {
    const fixed = estimate.fixed_turn_cost_estimate as {
      projections: Array<{ projected_turns: number; total_cost_usd: number }>;
    };
    expect(fixed.projections.map((projection) => projection.projected_turns)).toEqual([
      5, 10, 30,
    ]);
    for (const projection of fixed.projections) {
      expect(projection.total_cost_usd).toBeGreaterThan(0);
    }
  }
});

test("selector retains projected costs for OpenAI subscription candidates", async () => {
  const sol = "openai/gpt-5.6-sol";
  const luna = "openai/gpt-5.6-luna";
  const candidates = [sol, luna];
  const costs: Record<
    string,
    { input: number; output: number; cached_input: number; cache_write: number }
  > = {
    [sol]: { input: 4, output: 20, cached_input: 0.4, cache_write: 5 },
    [luna]: { input: 0.2, output: 1.2, cached_input: 0.02, cache_write: 0.25 },
  };
  testState.selectorResponse = {
    stopReason: "stop",
    content: [{
      type: "text",
      text: JSON.stringify({
        selected_model: luna,
        reasoning_effort: "medium",
        reason: "cheaper",
      }),
    }],
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: candidates,
      model_thinking_levels: Object.fromEntries(
        candidates.map((model) => [model, ["medium"]]),
      ),
      provider_keys: { "openai-codex": "subscription-token" },
      provider_key_sources: { "openai-codex": "user" },
      model_prices: costs,
      model_configs: Object.fromEntries(
        candidates.map((model) => [
          model,
          testModelConfig(model, costs[model], ["medium"], {
            provider: "openai-codex",
            api: "openai-codex-responses",
          }),
        ]),
      ),
      evals: [],
    },
  });

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "Inspect this repository" }],
  });
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  const selectorPayload = JSON.parse(
    interactionMessageText(testState.selectorRequests[0], 1),
  );
  const byModel = new Map(
    (selectorPayload.cost_estimates as Array<Record<string, unknown>>).map((estimate) => [
      estimate.model,
      estimate,
    ]),
  );
  for (const model of candidates) {
    const fixed = byModel.get(model)?.fixed_turn_cost_estimate as {
      projections: Array<{ projected_turns: number; total_cost_usd: number }>;
    };
    expect(fixed.projections.map((projection) => projection.projected_turns)).toEqual([
      5, 10, 30,
    ]);
    for (const projection of fixed.projections) {
      expect(projection.total_cost_usd).toBeGreaterThan(0);
    }
  }
});

test("warm incumbent prunes fake-cheap cold switches from the selector and audits them", async () => {
  const incumbent = "openai/gpt-5.2";
  // Slightly cheaper sticker prices, but a cold start against the incumbent's
  // 50k warm tokens erases the saving.
  const fakeCheap = "openai/gpt-5.2-lite";
  const turn2 = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "h".repeat(200_000) },
      { role: "assistant", content: "hi" },
      { role: "user", content: "next question" },
    ],
  };
  const { chain, fingerprints: fps } = chatPrefixEvidence(turn2);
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
          prompt_anchor_depth: 2,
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
  const selectorUserContent = interactionMessageText(testState.selectorRequests[0], 1);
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
          rank: 1,
          rank_total: 1,
          z_score: 0,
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
  expect(details.strategy).toBe("dari");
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
  const incumbent = "anthropic/claude-fable-5";
  const coldSwitch = "zai-org/GLM-5.2";
  const turn2 = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "summarize the full archive" },
      { role: "assistant", content: "archive summary complete" },
      { role: "user", content: "now extract the concrete action items" },
    ],
  };
  const { chain, fingerprints: fps } = chatPrefixEvidence(turn2);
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
        [incumbent]: {
          ...testModelConfig(
            incumbent,
            { input: 10, output: 50, cached_input: 1, cache_write: 12.5 },
            ["medium", "high", "xhigh"],
          ),
          context_window: 1_050_000,
        },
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
          provider_block_depth: 2,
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

  const selectorPayload = JSON.parse(interactionMessageText(testState.selectorRequests[0], 1));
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

function tenTurnCostUsd(estimate: Record<string, unknown>): number {
  const fixed = estimate.fixed_turn_cost_estimate as {
    projections: Array<{ projected_turns: number; total_cost_usd: number }>;
  };
  const projection = fixed.projections.find((entry) => entry.projected_turns === 10);
  if (projection === undefined) throw new Error("missing ten-turn cost projection");
  return projection.total_cost_usd;
}
