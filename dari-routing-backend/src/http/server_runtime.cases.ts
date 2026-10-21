import type { InteractionRequest } from "@mupt-ai/dari-gateway/interaction/types";
import { expect, test } from "bun:test";

import { buildProductionRoutingState } from "../context/routing_state";
import { internalChatCompletionsToInteraction } from "@mupt-ai/dari-gateway/protocol/input/chat_completions";
import {
  createExperimentRoutedRuntimeReporter,
  loadProductionRoutedRuntimeExperiment,
  RoutedRuntimeProviderSettledError,
  runExplicitRoutedInteraction,
  type SelectorAdapter,
  type SelectorBackend,
} from "../runtime/routed_runtime";
import type { ResolvedRouter } from "@mupt-ai/dari-gateway/types";
import {
  chatPrefixEvidence,
  DEFAULT_SELECTOR_MODEL,
  interactionMessageText,
  postChat,
  routerBase,
  routerFetchMock,
  testState,
} from "./server_test_fixture";

test("production Dari requests reuse the leased decision without invoking the selector", async () => {
  const payload = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "continue" },
    ],
  };
  const { chain, fingerprints } = chatPrefixEvidence(payload);
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      evals: [],
      prefix_hits: [{
        hash: chain[1],
        conversation_id: "c-routing-lease",
        model: "openai/gpt-4.1-mini",
        reasoning_bucket: "off",
        message_depth: 2,
        prompt_tokens: 2000,
        input_tokens: 0,
        cache_read_tokens: 1500,
        cache_write_tokens: 500,
        tool_choice_fp: fingerprints.tool_choice_fp,
        response_format_fp: fingerprints.response_format_fp,
        reason: "initial selector decision",
        updated_at: new Date().toISOString(),
      }],
    },
  });

  const response = await postChat(payload);
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(testState.selectorRequests).toEqual([]);
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "openai/gpt-4.1-mini",
  ]);
  expect(testState.ingestPayloads[0].decision_details).toMatchObject({
    routing_lease: {
      lease_turns: 10,
      completed_turns: 1,
      turn_in_lease: 2,
    },
  });
});

test("a newly arrived image ends a lease held by a text-only model and re-routes", async () => {
  const textTurns = [
    { role: "user", content: "hello" },
    { role: "assistant", content: "hi" },
  ];
  const payload = {
    model: "dari/routing",
    messages: [
      ...textTurns,
      {
        role: "user",
        content: [
          { type: "text", text: "now describe this" },
          { type: "image_url", image_url: { url: "data:image/png;base64,aGVsbG8=" } },
        ],
      },
    ],
  };
  // The stored hit covers the two text-only turns; the chain over that prefix
  // is unaffected by the image-bearing third message.
  const { chain } = chatPrefixEvidence({ ...payload, messages: textTurns });
  const { fingerprints } = chatPrefixEvidence(payload);
  testState.selectorResponse = {
    stopReason: "stop",
    content: [{
      type: "text",
      text: JSON.stringify({
        selected_model: "openai/gpt-4.1-mini",
        reasoning_effort: "off",
        reason: "accepts image input",
      }),
    }],
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      enabled_models: ["openai/gpt-4.1-mini", "deepseek-ai/DeepSeek-V4-Pro-0813"],
      provider_keys: { openai: "sk-managed-openai", fireworks: "sk-fireworks" },
      provider_key_sources: { openai: "managed", fireworks: "user" },
      evals: [],
      prefix_hits: [{
        hash: chain[1],
        conversation_id: "c-image-breaks-lease",
        model: "deepseek-ai/DeepSeek-V4-Pro-0813",
        reasoning_bucket: "high",
        message_depth: 2,
        prompt_tokens: 2000,
        input_tokens: 0,
        cache_read_tokens: 1500,
        cache_write_tokens: 500,
        tool_choice_fp: fingerprints.tool_choice_fp,
        response_format_fp: fingerprints.response_format_fp,
        reason: "initial selector decision",
        updated_at: new Date().toISOString(),
      }],
    },
  });

  const response = await postChat(payload);
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  // The leased model cannot accept the image, so the lease dissolves and the
  // selector re-routes among the image-capable candidates only.
  expect(testState.selectorRequests).toHaveLength(1);
  const selectorPayload = JSON.parse(interactionMessageText(testState.selectorRequests[0], 1));
  expect(selectorPayload.candidate_pairs).toEqual([
    { model: "openai/gpt-4.1-mini", thinking_level: "off" },
  ]);
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    DEFAULT_SELECTOR_MODEL,
    "openai/gpt-4.1-mini",
  ]);
  const details = testState.ingestPayloads[0].decision_details as Record<string, unknown>;
  expect(details).not.toHaveProperty("routing_lease");
  expect(details.candidate_pruning).toMatchObject({
    capability_pruned_models: [
      { model: "deepseek-ai/DeepSeek-V4-Pro-0813", reason: "image_input_unsupported" },
    ],
  });
});

test("credit exhaustion refuses the request before the lease is consulted", async () => {
  const payload = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "continue" },
    ],
  };
  const { chain, fingerprints } = chatPrefixEvidence(payload);
  testState.selectorResponse = {
    stopReason: "stop",
    content: [{
      type: "text",
      text: JSON.stringify({
        selected_model: "anthropic/claude-sonnet-4-6",
        reasoning_effort: "medium",
        reason: "use the available user key",
      }),
    }],
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...twoModelCredentials({
        credit_exhausted: true,
        provider_keys: {
          openai: "sk-managed-openai",
          anthropic: "sk-user-anthropic",
        },
        provider_key_sources: { openai: "managed", anthropic: "user" },
      }),
      prefix_hits: [{
        hash: chain[1],
        conversation_id: "c-exhausted-lease",
        model: "openai/gpt-4.1-mini",
        reasoning_bucket: "off",
        message_depth: 2,
        prompt_tokens: 2000,
        input_tokens: 0,
        cache_read_tokens: 1500,
        cache_write_tokens: 500,
        tool_choice_fp: fingerprints.tool_choice_fp,
        response_format_fp: fingerprints.response_format_fp,
        reason: "managed-key incumbent",
        updated_at: new Date().toISOString(),
      }],
    },
  });

  const response = await postChat(payload);
  await Bun.sleep(0);

  expect(response.status).toBe(402);
  expect(testState.providerCalls).toHaveLength(0);
});

test("without the Autorouting plan a multi-model router is refused before selection", async () => {
  globalThis.fetch = routerFetchMock({
    resolveResponse: twoModelCredentials({ autorouting_enabled: false }),
  });

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "hello" }],
  });

  expect(response.status).toBe(402);
  expect(JSON.stringify(await response.json())).toContain("autorouting_plan_required");
  expect(testState.selectorRequests).toEqual([]);
  expect(testState.providerCalls).toHaveLength(0);
});

test("an explicit dari/model request is served as chosen without the plan or selector", async () => {
  globalThis.fetch = routerFetchMock({
    resolveResponse: twoModelCredentials({ autorouting_enabled: false }),
  });

  const response = await postChat({
    model: "dari/model/anthropic/claude-sonnet-4-6",
    messages: [{ role: "user", content: "hello" }],
  });

  expect(response.status).toBe(200);
  expect(testState.selectorRequests).toEqual([]);
  expect(testState.providerCalls.map((call) => call.model)).toContain("anthropic/claude-sonnet-4-6");
  expect(testState.providerCalls.map((call) => call.model)).not.toContain("openai/gpt-4.1-mini");
});

test("an explicit dari/model request for a model the router does not enable is refused", async () => {
  globalThis.fetch = routerFetchMock({ resolveResponse: twoModelCredentials() });

  const response = await postChat({
    model: "dari/model/openai/gpt-5.6-sol",
    messages: [{ role: "user", content: "hello" }],
  });

  expect(response.status).toBe(400);
  expect(JSON.stringify(await response.json())).toContain("model_not_enabled");
  expect(testState.providerCalls).toHaveLength(0);
});

test("without the Autorouting plan a single-model Gateway router still serves", async () => {
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      prefix_hits: [],
      autorouting_enabled: false,
      model_thinking_levels: { "openai/gpt-4.1-mini": ["off"] },
    },
  });

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "hello" }],
  });

  expect(response.status).toBe(200);
  expect(testState.providerCalls.length).toBeGreaterThan(0);
});

test("without the Autorouting plan a model with unlisted thinking levels is refused", async () => {
  globalThis.fetch = routerFetchMock({
    resolveResponse: { ...routerBase, prefix_hits: [], autorouting_enabled: false },
  });

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "hello" }],
  });

  expect(response.status).toBe(402);
  expect(testState.providerCalls).toHaveLength(0);
});

test("leased fallback becomes the next leased model after the primary fails", async () => {
  const payload = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "continue" },
    ],
  };
  const { chain, fingerprints } = chatPrefixEvidence(payload);
  testState.providerSoftErrorCountByModel["openai/gpt-4.1-mini"] = 1;
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...twoModelCredentials({
        model_fallback_enabled: true,
        fallback_requires_different_provider: true,
        primary_retries: 0,
      }),
      prefix_hits: [{
        hash: chain[1],
        conversation_id: "c-leased-fallback",
        model: "openai/gpt-4.1-mini",
        reasoning_bucket: "off",
        message_depth: 2,
        prompt_tokens: 2000,
        input_tokens: 0,
        cache_read_tokens: 1500,
        cache_write_tokens: 500,
        tool_choice_fp: fingerprints.tool_choice_fp,
        response_format_fp: fingerprints.response_format_fp,
        reason: "leased primary",
        next_model: "openai/gpt-4.1-mini",
        next_reasoning_effort: "off",
        lease_turns_remaining: 8,
        updated_at: new Date().toISOString(),
      }],
    },
  });

  const response = await postChat(payload);
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(testState.selectorRequests).toEqual([]);
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "openai/gpt-4.1-mini",
    "anthropic/claude-sonnet-4-6",
  ]);
  const fallbackPrefix = testState.prefixStatePayloads[0].prefix_entry as Record<string, unknown>;
  expect(fallbackPrefix).toMatchObject({
    model: "anthropic/claude-sonnet-4-6",
    next_model: "anthropic/claude-sonnet-4-6",
    next_reasoning_effort: "medium",
    lease_turns_remaining: 7,
  });

  testState.providerCalls = [];
  testState.ingestPayloads = [];
  testState.prefixStatePayloads = [];
  const nextPayload = {
    ...payload,
    messages: [
      ...payload.messages,
      { role: "assistant", content: "hello" },
      { role: "user", content: "continue again" },
    ],
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...twoModelCredentials({
        model_fallback_enabled: true,
        fallback_requires_different_provider: true,
        primary_retries: 0,
      }),
      prefix_hits: [{
        ...fallbackPrefix,
        hash: fallbackPrefix.prefix_hash,
        updated_at: new Date().toISOString(),
      }],
    },
  });

  const nextResponse = await postChat(nextPayload);
  await Bun.sleep(0);

  expect(nextResponse.status).toBe(200);
  expect(testState.selectorRequests).toEqual([]);
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "anthropic/claude-sonnet-4-6",
  ]);
  expect(testState.ingestPayloads[0].decision_details).toMatchObject({
    decision_source: "lease_hold",
    lease_hold: {
      model: "anthropic/claude-sonnet-4-6",
      turns_remaining_after: 6,
    },
  });
});

test("injected selector drives the shared routed runtime and provider output normalization", async () => {
  testState.providerUsageOverride = {
    input: 1100,
    output: 7,
    cacheRead: 200,
    cacheWrite: 5,
    totalTokens: 1312,
    cost: {
      input: 0.011,
      output: 0.021,
      cacheRead: 0.003,
      cacheWrite: 0.004,
      total: 0.039,
    },
  };
  const seenCandidates: string[] = [];
  const selectorAdapter: SelectorAdapter = async (args) => {
    seenCandidates.push(...args.candidates.map((candidate) => `${candidate.model}:${candidate.reasoningEffort}`));
    return {
      decision: {
        selectedModel: "anthropic/claude-sonnet-4-6",
        reasoningEffort: "medium",
        reason: "test injected selector",
      },
      selectorModel: "grpo-test-selector",
      candidates: args.candidates,
      selectorInput: args.selectorInput,
      selectorRequest: args.selectorRequest,
      outputText: '{"action":"B"}',
      usage: null,
      latencyMs: Date.now() - args.startedAt,
    };
  };

  const result = await runExplicitRoutedInteraction({
    routerId: "rtr_managed",
    interaction: {
      sourceProtocol: "openai_chat",
      model: "dari/routing",
      items: [{
        type: "message",
        role: "user",
        content: [{ type: "text", text: "debug this" }],
        contentShape: "string",
      }],
      tools: [],
      parallelToolCalls: false,
      generation: {},
      promptCacheKey: "grpo-cache-key",
      stream: false,
    },
    credentials: twoModelCredentials({ model_fallback_enabled: false }),
    selectorBackend: testSelectorBackend(selectorAdapter),
    reporter: createExperimentRoutedRuntimeReporter(),
  });

  expect(seenCandidates).toContain("anthropic/claude-sonnet-4-6:medium");
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "anthropic/claude-sonnet-4-6",
  ]);
  expect(result.routing).toMatchObject({
    selectedModel: "anthropic/claude-sonnet-4-6",
    reasoningEffort: "medium",
  });
  expect(result.output.usage.cost.total).toBe(0.039);
  expect(testState.providerCalls[0]?.sessionId).toBe("grpo-cache-key");
  const prefixHit = result.prefixHit;
  expect(prefixHit).toBeDefined();
  if (prefixHit === undefined) throw new Error("expected completed prefix hit");
  expect(prefixHit).toMatchObject({
    model: "anthropic/claude-sonnet-4-6",
    next_model: "anthropic/claude-sonnet-4-6",
    next_reasoning_effort: "medium",
    reasoning_bucket: "medium",
    message_depth: 2,
    provider_block_depth: 1,
    prompt_tokens: 1305,
    input_tokens: 1100,
    cache_read_tokens: 200,
    cache_write_tokens: 5,
  });
  expect(prefixHit.hash).toHaveLength(64);
  const nextState = await buildProductionRoutingState({
    routerId: "rtr_managed",
    interaction: internalChatCompletionsToInteraction({
      model: "dari/routing",
      messages: [
        { role: "user", content: "debug this" },
        { role: "assistant", content: "hello" },
        { role: "user", content: "keep going" },
      ],
    }),
    credentials: twoModelCredentials({ prefix_hits: [prefixHit] }),
  });
  expect(nextState.routing.conversationId).toBe(prefixHit.conversation_id);
  const continuedEstimate = nextState.routing.costEstimates.find(
    (estimate) => estimate.model === "anthropic/claude-sonnet-4-6",
  );
  expect(continuedEstimate?.warm_tokens).toBeGreaterThan(0);
  expect(continuedEstimate?.est_prompt_tokens).toBeGreaterThan(
    prefixHit.prompt_tokens,
  );
  expect(JSON.stringify(result)).not.toContain("sk-anthropic");
});

test("production routing state uses public evals only as imputation references", async () => {
  const nextState = await buildProductionRoutingState({
    routerId: "rtr_managed",
    interaction: internalChatCompletionsToInteraction({
      model: "dari/routing",
      messages: [{ role: "user", content: "debug this" }],
    }),
    credentials: twoModelCredentials({
      eval_score_imputation: true,
      evals: [selectedImputationEval()],
      public_eval_catalog: [imputationCalibrationCard()],
    }),
  });

  expectImputedSelectedEval(nextState.selectorInput.imported_evals);
});

test("production routing state omits task and lease history when lease context is disabled", async () => {
  const interaction: InteractionRequest = {
    sourceProtocol: "openai_responses",
    model: "dari/routing",
    items: [
      {
        type: "message",
        role: "user",
        content: [{ type: "text", text: "debug this" }],
        contentShape: "parts",
      },
      {
        type: "message",
        role: "assistant",
        content: [{ type: "text", text: "hello" }],
        contentShape: "parts",
      },
      {
        type: "message",
        role: "user",
        content: [{ type: "text", text: "keep going" }],
        contentShape: "parts",
      },
    ],
    tools: [],
    generation: {},
    stream: false,
  };
  const disabled = await buildProductionRoutingState({
    routerId: "rtr_managed",
    interaction,
    credentials: twoModelCredentials({ lease_context_enabled: false }),
  });
  expect("task" in disabled.selectorInput).toBe(false);
  expect("lease_history" in disabled.selectorInput).toBe(false);

  // Absent means enabled: frozen training resolves predate the key and must
  // keep producing lease context.
  const enabled = await buildProductionRoutingState({
    routerId: "rtr_managed",
    interaction,
    credentials: twoModelCredentials(),
  });
  expect("task" in enabled.selectorInput).toBe(false);
  expect(enabled.selectorInput.lease_history).toEqual([]);
});

test("production routing state consumes canonical interactions directly", async () => {
  const state = await buildProductionRoutingState({
    routerId: "rtr_managed",
    interaction: {
      sourceProtocol: "openai_responses",
      model: "dari/routing",
      items: [{
        type: "message",
        role: "user",
        content: [{ type: "text", text: "debug this" }],
        contentShape: "parts",
      }],
      tools: [],
      generation: {},
      stream: false,
    },
    credentials: twoModelCredentials(),
  });
  expect(state.selectorInput.messages).toEqual([
    { role: "user", content: [{ type: "text", text: "debug this" }] },
  ]);
});

test("shared runtime speculatively serves the compatible previous decision while injected selector runs", async () => {
  let releaseSelector: () => void = () => {};
  const selectorGate = new Promise<void>((resolve) => {
    releaseSelector = resolve;
  });
  const reporter = createExperimentRoutedRuntimeReporter();
  const selectorAdapter: SelectorAdapter = async (args) => {
    await selectorGate;
    return {
      decision: {
        selectedModel: "anthropic/claude-sonnet-4-6",
        reasoningEffort: "medium",
        reason: "next turn should switch",
        leaseTurnsRemaining: 4,
      },
      selectorModel: "grpo-test-selector",
      candidates: args.candidates,
      selectorInput: args.selectorInput,
      selectorRequest: args.selectorRequest,
      outputText: '{"action":"B"}',
      usage: null,
      latencyMs: Date.now() - args.startedAt,
    };
  };

  const resultPromise = runExplicitRoutedInteraction({
    routerId: "rtr_managed",
    interaction: internalChatCompletionsToInteraction({
      model: "dari/routing",
      messages: [{ role: "user", content: "hard follow-up" }],
    }),
    credentials: twoModelCredentials({
      model_fallback_enabled: false,
      speculative_routing: true,
    }),
    previousDecision: {
      model: "openai/gpt-4.1-mini",
      reasoningEffort: "off",
      reason: "prior turn",
    },
    selectorBackend: testSelectorBackend(selectorAdapter),
    reporter,
  });
  await Bun.sleep(0);

  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "openai/gpt-4.1-mini",
  ]);
  releaseSelector();
  const result = await resultPromise;

  expect(result.routing.selectedModel).toBe("openai/gpt-4.1-mini");
  expect(reporter.decisionDetails.selector_lease_turns).toBe(5);
  expect(reporter.decisionDetails.speculative_routing).toMatchObject({
    serving_model: "openai/gpt-4.1-mini",
    next_model: "anthropic/claude-sonnet-4-6",
    next_reasoning_effort: "medium",
  });
});

test("speculative fallback inherits a newly granted lease", async () => {
  testState.providerSoftErrorCountByModel["openai/gpt-4.1-mini"] = 1;
  const selectorAdapter: SelectorAdapter = async (args) => ({
    decision: {
      selectedModel: "openai/gpt-4.1-mini",
      reasoningEffort: "off",
      reason: "keep the incumbent",
      leaseTurnsRemaining: 4,
    },
    fallbackDecision: {
      selectedModel: "anthropic/claude-sonnet-4-6",
      reasoningEffort: "medium",
      reason: "provider fallback",
    },
    selectorModel: "grpo-test-selector",
    candidates: args.candidates,
    selectorInput: args.selectorInput,
    selectorRequest: args.selectorRequest,
    outputText: '{"action":"A"}',
    usage: null,
    latencyMs: Date.now() - args.startedAt,
  });

  const result = await runExplicitRoutedInteraction({
    routerId: "rtr_managed",
    interaction: internalChatCompletionsToInteraction({
      model: "dari/routing",
      messages: [{ role: "user", content: "hard follow-up" }],
    }),
    credentials: twoModelCredentials({
      primary_retries: 0,
      model_fallback_enabled: true,
      speculative_routing: true,
    }),
    previousDecision: {
      model: "openai/gpt-4.1-mini",
      reasoningEffort: "off",
      reason: "prior turn",
    },
    selectorBackend: testSelectorBackend(selectorAdapter),
  });

  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "openai/gpt-4.1-mini",
    "anthropic/claude-sonnet-4-6",
  ]);
  expect(result.routing).toMatchObject({
    selectedModel: "anthropic/claude-sonnet-4-6",
    leaseTurnsRemaining: 4,
  });
});

test("in-process speculative runtime surfaces injected selector failures", async () => {
  const reporter = createExperimentRoutedRuntimeReporter();
  const selectorAdapter: SelectorAdapter = async () => {
    throw new Error("policy unavailable");
  };

  await expect(
    runExplicitRoutedInteraction({
      routerId: "rtr_managed",
      interaction: internalChatCompletionsToInteraction({
        model: "dari/routing",
        messages: [{ role: "user", content: "hard follow-up" }],
      }),
      credentials: twoModelCredentials({
        model_fallback_enabled: false,
        speculative_routing: true,
      }),
      previousDecision: {
        model: "openai/gpt-4.1-mini",
        reasoningEffort: "off",
        reason: "prior turn",
      },
      selectorBackend: testSelectorBackend(selectorAdapter),
      reporter,
    }),
  ).rejects.toThrow("policy unavailable");

  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "openai/gpt-4.1-mini",
  ]);
  expect(reporter.decisionDetails.speculative_routing).toBeUndefined();
});

test("in-process speculative selector failures preserve settled provider usage", async () => {
  testState.providerUsageOverride = {
    input: 17,
    output: 3,
    cacheRead: 2,
    cacheWrite: 1,
    totalTokens: 23,
    cost: {
      input: 0.017,
      output: 0.009,
      cacheRead: 0.002,
      cacheWrite: 0.001,
      total: 0.029,
    },
  };
  const selectorAdapter: SelectorAdapter = async () => {
    throw new Error("policy unavailable after provider start");
  };

  try {
    await runExplicitRoutedInteraction({
      routerId: "rtr_managed",
      interaction: internalChatCompletionsToInteraction({
        model: "dari/routing",
        messages: [{ role: "user", content: "hard follow-up" }],
      }),
      credentials: twoModelCredentials({
        model_fallback_enabled: false,
        speculative_routing: true,
      }),
      previousDecision: {
        model: "openai/gpt-4.1-mini",
        reasoningEffort: "off",
        reason: "prior turn",
      },
      selectorBackend: testSelectorBackend(selectorAdapter),
      reporter: createExperimentRoutedRuntimeReporter(),
    });
    throw new Error("expected routed runtime to fail");
  } catch (error) {
    expect(error).toBeInstanceOf(RoutedRuntimeProviderSettledError);
    expect((error as RoutedRuntimeProviderSettledError).runtimeResult).toMatchObject({
      routing: {
        selectedModel: "openai/gpt-4.1-mini",
        reasoningEffort: "off",
      },
      output: {
        usage: {
          input: 17,
          output: 3,
          cost: { total: 0.029 },
        },
      },
    });
  }
});

test("imputation learns from unselected public evals without exposing them", async () => {
  const calibrationCard = imputationCalibrationCard();
  const staleCard = {
    ...calibrationCard,
    id: "eval_stale",
    name: "Stale Card",
    updated_at: null,
  };
  let importedEvals: Array<Record<string, unknown>> = [];
  const selectorAdapter: SelectorAdapter = async (args) => {
    const input = args.selectorInput as {
      imported_evals?: Array<Record<string, unknown>>;
    };
    importedEvals = input.imported_evals ?? [];
    return {
      decision: {
        selectedModel: "anthropic/claude-sonnet-4-6",
        reasoningEffort: "medium",
        reason: "test injected selector",
      },
      selectorModel: "grpo-test-selector",
      candidates: args.candidates,
      selectorInput: args.selectorInput,
      selectorRequest: args.selectorRequest,
      outputText: '{"action":"A"}',
      usage: null,
      latencyMs: Date.now() - args.startedAt,
    };
  };
  const result = await runExplicitRoutedInteraction({
    routerId: "rtr_managed",
    interaction: internalChatCompletionsToInteraction({
      model: "dari/routing",
      messages: [{ role: "user", content: "hello catalog" }],
    }),
    credentials: twoModelCredentials({
      eval_score_imputation: true,
      evals: [selectedImputationEval()],
      public_eval_catalog: [calibrationCard, staleCard],
    } as Partial<ResolvedRouter>),
    selectorBackend: testSelectorBackend(selectorAdapter),
  });
  expect(result.routing.selectedModel).toBe("anthropic/claude-sonnet-4-6");
  expectImputedSelectedEval(importedEvals);
});

test("runtime experiments preserve hidden calibration for custom source routers", async () => {
  const selectedEval = selectedImputationEval();
  const calibrationCard = imputationCalibrationCard();
  const experiment = await loadProductionRoutedRuntimeExperiment({
    routerId: "rtr_managed",
    organizationId: "org_1",
    evalScoreImputation: true,
    frozenCredentials: twoModelCredentials({
      routing_strategy: "custom",
      eval_score_imputation: true,
      public_eval_catalog: [calibrationCard],
    }),
  });
  const stateArgs = {
    interaction: internalChatCompletionsToInteraction({
      model: "dari/routing",
      messages: [{ role: "user" as const, content: "debug this" }],
    }),
    evals: [selectedEval],
    candidates: [
      {
        model: "anthropic/claude-sonnet-4-6",
        reasoningEffort: "medium" as const,
      },
    ],
  };

  const state = await experiment.buildRoutingState(stateArgs);
  expectImputedSelectedEval(state.selectorInput.imported_evals);

  let runtimeEvals: Array<Record<string, unknown>> = [];
  const result = await experiment.runRoutedInteraction({
    ...stateArgs,
    selectorBackend: testSelectorBackend(async (args) => {
      runtimeEvals = args.selectorInput.imported_evals;
      return {
        decision: {
          selectedModel: "anthropic/claude-sonnet-4-6",
          reasoningEffort: "medium",
          reason: "test injected selector",
        },
        selectorModel: "grpo-test-selector",
        candidates: args.candidates,
        selectorInput: args.selectorInput,
        selectorRequest: args.selectorRequest,
        outputText: '{"action":"A"}',
        usage: null,
        latencyMs: Date.now() - args.startedAt,
      };
    }),
  });
  expect(result.routing.selectedModel).toBe("anthropic/claude-sonnet-4-6");
  expectImputedSelectedEval(runtimeEvals);
});

test("runtime experiments show evals raw when imputation is off", async () => {
  const experiment = await loadProductionRoutedRuntimeExperiment({
    routerId: "rtr_managed",
    organizationId: "org_1",
    evalScoreImputation: false,
    frozenCredentials: twoModelCredentials({
      routing_strategy: "custom",
      eval_score_imputation: true,
      public_eval_catalog: [imputationCalibrationCard()],
    }),
  });
  const stateArgs = {
    interaction: internalChatCompletionsToInteraction({
      model: "dari/routing",
      messages: [{ role: "user" as const, content: "debug this" }],
    }),
    evals: [selectedImputationEval()],
    candidates: [
      {
        model: "anthropic/claude-sonnet-4-6",
        reasoningEffort: "medium" as const,
      },
    ],
  };

  const state = await experiment.buildRoutingState(stateArgs);
  const scores = state.selectorInput.imported_evals.flatMap(
    (card) => (card["scores"] as Array<Record<string, unknown>> | undefined) ?? [],
  );
  expect(scores.some((score) => score["imputed"] === true)).toBe(false);
  expect(scores.some((score) => score["score"] === 60)).toBe(false);
});

test("runtime experiments never fall back to a model the policy did not choose", async () => {
  testState.providerSoftErrorCountByModel["anthropic/claude-sonnet-4-6"] = 1;
  const experiment = await loadProductionRoutedRuntimeExperiment({
    routerId: "rtr_managed",
    organizationId: "org_1",
    evalScoreImputation: false,
    frozenCredentials: twoModelCredentials({
      model_fallback_enabled: true,
      fallback_requires_different_provider: true,
      primary_retries: 0,
    }),
  });

  await expect(experiment.runRoutedInteraction({
    interaction: internalChatCompletionsToInteraction({
      model: "dari/routing",
      messages: [{ role: "user" as const, content: "debug this" }],
    }),
    evals: [],
    selectorBackend: testSelectorBackend(async (args) => ({
      decision: {
        selectedModel: "anthropic/claude-sonnet-4-6",
        reasoningEffort: "medium",
        reason: "test injected selector",
      },
      selectorModel: "grpo-test-selector",
      candidates: args.candidates,
      selectorInput: args.selectorInput,
      selectorRequest: args.selectorRequest,
      outputText: '{"action":"A"}',
      usage: null,
      latencyMs: Date.now() - args.startedAt,
    })),
  })).rejects.toThrow();
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    "anthropic/claude-sonnet-4-6",
  ]);
});

test("runtime experiments refuse imputation without a calibration catalog", async () => {
  await expect(loadProductionRoutedRuntimeExperiment({
    routerId: "rtr_managed",
    organizationId: "org_1",
    evalScoreImputation: true,
    frozenCredentials: twoModelCredentials({ public_eval_catalog: [] }),
  })).rejects.toThrow("needs the router resolution's public eval catalog");
});

function selectedImputationEval(): NonNullable<ResolvedRouter["evals"]>[number] {
  return {
    id: "eval_selected",
    name: "Selected Eval",
    description: null,
    min_score: 0,
    max_score: 100,
    scores: [
      {
        model_id: "anthropic/claude-sonnet-4-6",
        score: 80,
        notes: null,
        thinking_level: "high",
      },
    ],
  };
}

function imputationCalibrationCard(): NonNullable<
  ResolvedRouter["public_eval_catalog"]
>[number] {
  return {
    id: "eval_calibration",
    name: "Calibration Only",
    description: "Supplies measured thinking-level ratios.",
    min_score: 0,
    max_score: 100,
    source_id: "src_vals",
    source_name: "Vals AI",
    source_url: "https://example.invalid/calibration",
    harness: "leaderboard",
    updated_at: "2026-07-17T00:00:00Z",
    scores: [
      {
        model_id: "anthropic/calibration-model",
        score: 80,
        notes: null,
        thinking_level: "high",
      },
      {
        model_id: "anthropic/calibration-model",
        score: 60,
        notes: null,
        thinking_level: "medium",
      },
      {
        model_id: "openai/calibration-model",
        score: 20,
        notes: null,
        thinking_level: "high",
      },
      {
        model_id: "openai/calibration-model",
        score: 40,
        notes: null,
        thinking_level: "medium",
      },
    ],
  };
}

function expectImputedSelectedEval(evals: Array<Record<string, unknown>>): void {
  expect(evals).toHaveLength(1);
  expect(evals[0]?.["name"]).toBe("Selected Eval");
  expect(evals[0]?.["scores"]).toEqual([
    expect.objectContaining({
      model_id: "anthropic/claude-sonnet-4-6",
      thinking_level: "medium",
      score: 60,
      imputed: true,
    }),
  ]);
}

function twoModelCredentials(
  overrides: Partial<ResolvedRouter> = {},
): ResolvedRouter {
  return {
    ...routerBase,
    routing_strategy: "dari",
    enabled_models: ["openai/gpt-4.1-mini", "anthropic/claude-sonnet-4-6"],
    provider_keys: {
      openai: "sk-managed-openai",
      anthropic: "sk-anthropic",
    },
    provider_key_sources: { openai: "managed", anthropic: "user" },
    model_thinking_levels: {
      "openai/gpt-4.1-mini": ["off"],
      "anthropic/claude-sonnet-4-6": ["medium"],
    },
    evals: [],
    ...overrides,
  } as ResolvedRouter;
}

function testSelectorBackend(select: SelectorAdapter): SelectorBackend {
  return {
    selectorModel: "grpo-test-selector",
    contextWindowChars: async () => 262_144,
    select,
  };
}
