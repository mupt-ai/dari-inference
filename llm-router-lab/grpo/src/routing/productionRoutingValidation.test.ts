import { afterEach, describe, expect, it, vi } from "vitest";

import type { JsonObject } from "../types.js";

const RUNTIME_MODULE = "@dari/routing-backend/routed-runtime";

afterEach(() => {
  vi.doUnmock(RUNTIME_MODULE);
  vi.resetModules();
});

describe("production routing experiment validation", () => {
  it("rejects malformed runtime module and experiment shapes", async () => {
    await expect(loadWithRuntime({
      loadProductionRoutedRuntimeExperiment: undefined,
    })).rejects.toThrow(
      "does not export loadProductionRoutedRuntimeExperiment",
    );
    await expect(loadWithRuntime({
      loadProductionRoutedRuntimeExperiment: async () => [],
    })).rejects.toThrow("production routed runtime experiment must be an object");
    await expect(loadWithExperiment({
      publicEvalCatalog: {},
    })).rejects.toThrow("publicEvalCatalog must be an array");
    await expect(loadWithExperiment({
      sourceRoutingStrategy: 123,
    })).rejects.toThrow("sourceRoutingStrategy must be a string or null");
    await expect(loadWithExperiment({
      buildRoutingState: undefined,
    })).rejects.toThrow("does not expose buildRoutingState");
    await expect(loadWithExperiment({
      runRoutedChatCompletion: undefined,
    })).rejects.toThrow("does not expose runRoutedChatCompletion");
    await expect(loadWithExperiment({
      speculativeRouting: "false",
    })).rejects.toThrow("speculativeRouting must be a boolean");
  });

  it("keeps the lab surface JSON-shaped and rejects malformed state/results", async () => {
    const experiment = await loadWithExperiment({
      sourceRoutingStrategy: undefined,
      speculativeRouting: true,
      buildRoutingState: async () => ({
        routing: { candidates: [] },
        selectorInput: { candidate_pairs: [] },
      }),
      runRoutedChatCompletion: async () => ({
        routing: {
          selectedModel: "openai/gpt-4.1-mini",
          reasoningEffort: "off",
          reason: "test",
        },
        output: { usage },
        prefixHit: { hash: "a".repeat(64), conversation_id: "conversation-1" },
      }),
    });

    expect(experiment.sourceRoutingStrategy).toBeNull();
    expect(experiment.speculativeRouting).toBe(true);
    await expect(experiment.buildRoutingState({
      request: {},
      evals: [],
    })).resolves.toEqual({
      routing: { candidates: [] },
      selectorInput: { candidate_pairs: [] },
    });
    await expect(experiment.runRoutedChatCompletion({
      request: {},
      evals: [],
      selectorBackend: {
        selectorModel: "test",
        contextWindowChars: async () => 1,
        select: async () => {
          throw new Error("unused");
        },
      },
    })).resolves.toEqual({
      routing: {
        selectedModel: "openai/gpt-4.1-mini",
        reasoningEffort: "off",
        reason: "test",
      },
      output: { usage },
      prefixHit: { hash: "a".repeat(64), conversation_id: "conversation-1" },
    });

    const badState = await loadWithExperiment({
      buildRoutingState: async () => undefined,
    });
    await expect(badState.buildRoutingState({ request: {}, evals: [] })).rejects.toThrow(
      "Production routing state is not JSON serializable",
    );

    const badResult = await loadWithExperiment({
      runRoutedChatCompletion: async () => ({
        routing: {
          selectedModel: "",
          reasoningEffort: "off",
        },
        output: {},
      }),
    });
    await expect(badResult.runRoutedChatCompletion({
      request: {},
      evals: [],
      selectorBackend: {
        selectorModel: "test",
        contextWindowChars: async () => 1,
        select: async () => {
          throw new Error("unused");
        },
      },
    })).rejects.toThrow("selectedModel must be a non-empty string");
  });
});

async function loadWithExperiment(overrides: Record<string, unknown>) {
  return loadWithRuntime({
    loadProductionRoutedRuntimeExperiment: async () => ({
      publicEvalCatalog: [],
      sourceRoutingStrategy: "slm",
      speculativeRouting: false,
      buildRoutingState: async () => ({
        routing: {},
        selectorInput: {},
      }),
      runRoutedChatCompletion: async () => ({
        routing: {
          selectedModel: "openai/gpt-4.1-mini",
          reasoningEffort: "off",
          reason: "test",
        },
        output: {},
      }),
      ...overrides,
    }),
  });
}

async function loadWithRuntime(runtime: Record<string, unknown>) {
  vi.resetModules();
  vi.doMock(RUNTIME_MODULE, () => runtime);
  const { loadProductionRoutingExperiment } = await import("./productionRouting.js");
  return loadProductionRoutingExperiment({
    routerId: "rtr_test",
    organizationId: "org_test",
  });
}

const usage: JsonObject = {
  input: 1,
  output: 1,
  cacheRead: 0,
  cacheWrite: 0,
  totalTokens: 2,
  cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
};
