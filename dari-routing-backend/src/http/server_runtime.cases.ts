import { optionsFingerprints, prefixChain } from "@mupt-ai/dari-router/policy-engine";
import { expect, test } from "bun:test";

import { buildProductionRoutingState } from "../context/routing_state";
import { internalChatCompletionsToInteraction } from "../protocol/input/chat_completions";
import {
  createExperimentRoutedRuntimeReporter,
  RoutedRuntimeProviderSettledError,
  runExplicitRoutedInteraction,
  type SelectorAdapter,
  type SelectorBackend,
} from "../runtime/routed_runtime";
import type { ResolvedRouter } from "../types";
import {
  DEFAULT_SELECTOR_MODEL,
  postChat,
  routerBase,
  routerFetchMock,
  testState,
} from "./server_test_fixture";

test("production SLM requests reuse the leased decision without invoking the selector", async () => {
  const payload = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "continue" },
    ],
  };
  const chain = prefixChain("rtr_managed", payload);
  const fingerprints = optionsFingerprints(payload);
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
        block_depth: 1,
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

test("credit exhaustion bypasses the lease so the selector can choose a user-owned key", async () => {
  const payload = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "continue" },
    ],
  };
  const chain = prefixChain("rtr_managed", payload);
  const fingerprints = optionsFingerprints(payload);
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
        block_depth: 1,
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

  expect(response.status).toBe(200);
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    DEFAULT_SELECTOR_MODEL,
    "anthropic/claude-sonnet-4-6",
  ]);
  expect(response.headers.get("x-dari-provider-key-source")).toBe("user");
  expect(testState.ingestPayloads[0].decision_details).not.toHaveProperty(
    "routing_lease",
  );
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
  const chain = prefixChain("rtr_managed", payload);
  const fingerprints = optionsFingerprints(payload);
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
        block_depth: 1,
        prompt_tokens: 2000,
        input_tokens: 0,
        cache_read_tokens: 1500,
        cache_write_tokens: 500,
        tool_choice_fp: fingerprints.tool_choice_fp,
        response_format_fp: fingerprints.response_format_fp,
        reason: "leased primary",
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
  expect(testState.prefixStatePayloads[0].prefix_entry).toMatchObject({
    model: "anthropic/claude-sonnet-4-6",
    next_model: "anthropic/claude-sonnet-4-6",
    next_reasoning_effort: "medium",
  });
});

test("production handler continues through the default production selector", async () => {
  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "hello" }],
  });

  expect(response.status).toBe(200);
  expect(testState.providerCalls.map((call) => call.model)).toEqual([
    DEFAULT_SELECTOR_MODEL,
    "openai/gpt-4.1-mini",
  ]);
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
    interaction: internalChatCompletionsToInteraction({
      model: "dari/routing",
      messages: [{ role: "user", content: "debug this" }],
      prompt_cache_key: "grpo-cache-key",
    }),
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
    block_depth: 1,
    provider_block_depth: 1,
    prompt_tokens: 1305,
    input_tokens: 1100,
    cache_read_tokens: 200,
    cache_write_tokens: 5,
  });
  expect(prefixHit.hash).toHaveLength(64);
  const nextState = await buildProductionRoutingState({
    routerId: "rtr_managed",
    request: {
      model: "dari/routing",
      messages: [
        { role: "user", content: "debug this" },
        { role: "assistant", content: "hello" },
        { role: "user", content: "keep going" },
      ],
    },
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

test("production routing state validates internal Chat request shape", async () => {
  await expect(buildProductionRoutingState({
    routerId: "rtr_managed",
    request: {
      model: "dari/routing",
      messages: [],
    },
    credentials: twoModelCredentials(),
  })).rejects.toThrow("messages must include at least one message");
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
  expect(reporter.decisionDetails.speculative_routing).toMatchObject({
    serving_model: "openai/gpt-4.1-mini",
    next_model: "anthropic/claude-sonnet-4-6",
    next_reasoning_effort: "medium",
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


test("slm routing feeds public catalog evals into the selector input; custom does not", async () => {
  const catalogCard = {
    id: "eval_tb21",
    name: "Terminal-Bench 2.1",
    description: "Sandboxed terminal tasks.",
    min_score: 0,
    max_score: 100,
    source_id: "src_vals",
    source_name: "Vals AI",
    source_url: "https://example.invalid/tb21",
    harness: "leaderboard",
    updated_at: "2026-07-17T00:00:00Z",
    scores: [
      {
        model_id: "anthropic/claude-sonnet-4-6",
        score: 80.5,
        notes: null,
        thinking_level: "medium",
      },
    ],
  };
  const staleCard = {
    ...catalogCard,
    id: "eval_stale",
    name: "Stale Card",
    updated_at: null,
  };
  const seenEvalNames: string[] = [];
  const selectorAdapter: SelectorAdapter = async (args) => {
    const input = args.selectorInput as {
      imported_evals?: Array<Record<string, unknown>>;
    };
    seenEvalNames.push(
      ...(input.imported_evals ?? []).map((entry) => String(entry.name ?? entry.eval_name ?? "")),
    );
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
      public_eval_catalog: [catalogCard, staleCard],
    } as Partial<ResolvedRouter>),
    selectorBackend: testSelectorBackend(selectorAdapter),
  });
  expect(result.routing.selectedModel).toBe("anthropic/claude-sonnet-4-6");
  expect(seenEvalNames).toContain("Terminal-Bench 2.1");
  expect(seenEvalNames).not.toContain("Stale Card");
});

function twoModelCredentials(
  overrides: Partial<ResolvedRouter> = {},
): ResolvedRouter {
  return {
    ...routerBase,
    routing_strategy: "slm",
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
