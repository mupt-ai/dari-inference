import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterEach, describe, expect, it, vi } from "vitest";

import type { JsonObject } from "../types.js";
import type { ProductionInteractionRequest } from "./productionRouting.js";

const RUNTIME_MODULE = "@dari/routing-backend/routed-runtime";

afterEach(() => {
  vi.doUnmock(RUNTIME_MODULE);
  vi.doUnmock("../models/codexAuth.js");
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
      runRoutedInteraction: undefined,
    })).rejects.toThrow("does not expose runRoutedInteraction");
    await expect(loadWithExperiment({
      speculativeRouting: "false",
    })).rejects.toThrow("speculativeRouting must be a boolean");
  });

  it("keeps the training surface JSON-shaped and rejects malformed state/results", async () => {
    const experiment = await loadWithExperiment({
      sourceRoutingStrategy: undefined,
      speculativeRouting: true,
      buildRoutingState: async () => ({
        routing: { candidates: [] },
        selectorInput: { candidate_pairs: [] },
      }),
      runRoutedInteraction: async () => ({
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
      interaction: interaction(),
      evals: [],
    })).resolves.toEqual({
      routing: { candidates: [] },
      selectorInput: { candidate_pairs: [] },
    });
    await expect(experiment.runRoutedInteraction({
      interaction: interaction(),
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
    await expect(badState.buildRoutingState({
      interaction: interaction(),
      evals: [],
    })).rejects.toThrow(
      "Production routing state is not JSON serializable",
    );

    const badResult = await loadWithExperiment({
      runRoutedInteraction: async () => ({
        routing: {
          selectedModel: "",
          reasoningEffort: "off",
        },
        output: {},
      }),
    });
    await expect(badResult.runRoutedInteraction({
      interaction: interaction(),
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
      sourceRoutingStrategy: "dari",
      speculativeRouting: false,
      buildRoutingState: async () => ({
        routing: {},
        selectorInput: {},
      }),
      runRoutedInteraction: async () => ({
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

describe("frozen resolve provider keys", () => {
  const env = { ...process.env };

  afterEach(() => {
    process.env = { ...env };
  });

  it("fills missing provider keys from the environment", async () => {
    process.env.OPENAI_API_KEY = "sk-env";
    const { withEnvironmentProviderKeys } = await import("./productionRouting.js");

    const credentials = await withEnvironmentProviderKeys({
      enabled_models: ["openai/gpt-test", "fireworks/model-x"],
      provider_keys: { fireworks: "fw-existing" },
    });

    expect(credentials.provider_keys).toEqual({
      fireworks: "fw-existing",
      openai: "sk-env",
    });
  });

  it("fails loudly when a needed environment key is absent", async () => {
    delete process.env.ANTHROPIC_API_KEY;
    const { withEnvironmentProviderKeys } = await import("./productionRouting.js");

    await expect(
      withEnvironmentProviderKeys({ enabled_models: ["anthropic/claude-test"] }),
    ).rejects.toThrow("Frozen resolve needs provider keys from the environment: ANTHROPIC_API_KEY");
  });

  it("names unknown providers when no environment variable maps to them", async () => {
    const { withEnvironmentProviderKeys } = await import("./productionRouting.js");

    await expect(
      withEnvironmentProviderKeys({ enabled_models: ["mysteryco/model-y"] }),
    ).rejects.toThrow("Frozen resolve needs provider keys from the environment: mysteryco");
  });

  it("refuses a resolve without enabled_models", async () => {
    const { withEnvironmentProviderKeys } = await import("./productionRouting.js");

    await expect(withEnvironmentProviderKeys({})).rejects.toThrow(
      "Frozen resolve has no enabled_models",
    );
  });

  it("replaces redacted keys from the environment", async () => {
    process.env.FIREWORKS_API_KEY = "fw-env";
    const { withEnvironmentProviderKeys } = await import("./productionRouting.js");

    const credentials = await withEnvironmentProviderKeys({
      enabled_models: ["fireworks/model-x"],
      provider_keys: { fireworks: "<redacted>" },
    });

    expect(credentials.provider_keys).toEqual({ fireworks: "fw-env" });
  });

  it("hydrates and refreshes Codex OAuth for every routed call", async () => {
    const tokens = ["codex-initial", "codex-call-1", "codex-call-2"];
    const getCodexAccessToken = vi.fn(async () => tokens.shift() ?? "codex-extra");
    vi.doMock("../models/codexAuth.js", () => ({ getCodexAccessToken }));
    const observedKeys: string[] = [];
    const frozenResolve = {
      enabled_models: ["openai/gpt-test"],
      provider_keys: { openai: "<redacted>" },
      model_configs: {
        "openai/gpt-test": { provider: "openai", api: "openai-codex-responses" },
      },
    };
    const directory = await mkdtemp(join(tmpdir(), "dari-frozen-codex-"));
    const path = join(directory, "resolve.json");
    await writeFile(path, JSON.stringify(frozenResolve));
    try {
      const experiment = await loadWithRuntime({
        loadProductionRoutedRuntimeExperiment: async (args: Record<string, unknown>) => {
          const credentials = args.frozenCredentials as JsonObject;
          return {
            publicEvalCatalog: [],
            sourceRoutingStrategy: "dari",
            speculativeRouting: false,
            buildRoutingState: async () => ({ routing: {}, selectorInput: {} }),
            runRoutedInteraction: async () => {
              observedKeys.push(
                String((credentials.provider_keys as Record<string, string>).openai),
              );
              return {
                routing: {
                  selectedModel: "openai/gpt-test",
                  reasoningEffort: "low",
                  reason: "test",
                },
                output: {},
              };
            },
          };
        },
      }, { frozenResolvePath: path });

      const args = {
        interaction: {
          sourceProtocol: "openai_chat" as const,
          model: "dari/routing" as const,
          items: [],
          tools: [],
          generation: {},
          parallelToolCalls: false as const,
          stream: false as const,
        },
        evals: [],
        selectorBackend: {
          selectorModel: "test",
          contextWindowChars: async () => 1,
          select: async () => { throw new Error("unused"); },
        },
      };
      await experiment.runRoutedInteraction(args);
      await experiment.runRoutedInteraction(args);

      expect(getCodexAccessToken).toHaveBeenCalledTimes(3);
      expect(observedKeys).toEqual(["codex-call-1", "codex-call-2"]);
    } finally {
      await rm(directory, { recursive: true });
    }
  });

  it("rejects a frozen provider shared by Codex and API-key OpenAI models", async () => {
    const { withEnvironmentProviderKeys } = await import("./productionRouting.js");

    await expect(withEnvironmentProviderKeys({
      enabled_models: ["openai/gpt-codex", "openai/gpt-api"],
      model_configs: {
        "openai/gpt-codex": { api: "openai-codex-responses" },
        "openai/gpt-api": { api: "openai-responses" },
      },
    })).rejects.toThrow("mixes Codex OAuth and API-key OpenAI models");
  });
});

async function loadWithRuntime(
  runtime: Record<string, unknown>,
  options: { frozenResolvePath?: string } = {},
) {
  vi.resetModules();
  vi.doMock(RUNTIME_MODULE, () => runtime);
  const { loadProductionRoutingExperiment } = await import("./productionRouting.js");
  return loadProductionRoutingExperiment({
    routerId: "rtr_test",
    organizationId: "org_test",
    apiKey: "dak_test",
    ...options,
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

function interaction(): ProductionInteractionRequest {
  return {
    sourceProtocol: "openai_chat",
    model: "dari/routing",
    items: [],
    tools: [],
    parallelToolCalls: false,
    generation: {},
    stream: false,
  };
}
