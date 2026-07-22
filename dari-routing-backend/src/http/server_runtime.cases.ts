import { expect, test } from "bun:test";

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
  testState,
} from "./server_test_fixture";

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
    input: 11,
    output: 7,
    cacheRead: 3,
    cacheWrite: 5,
    totalTokens: 26,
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
  expect(JSON.stringify(result)).not.toContain("sk-anthropic");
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
