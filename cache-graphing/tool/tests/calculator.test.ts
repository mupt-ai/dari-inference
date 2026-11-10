import { describe, expect, test } from "bun:test";

import providerModelMappings from "../../../dari-backend/config/provider-model-mappings.json";
import routerModelCatalog from "../../../dari-backend/config/router-model-catalog.json";
import { calculateScenario, costForTurn, DEFAULT_SCENARIO, estimateCachedTokens } from "../src/core/calculator";
import {
  clonePreset,
  defaultCacheHitProbabilityForModel,
  defaultModelIdForProvider,
  modelById,
  modelsForProvider,
  pricingForModel
} from "../src/core/pricing";
import type { Provider, ScenarioInput, TokenShape } from "../src/core/types";

const MTOK = 1_000_000;

const shape = (): TokenShape => ({
  newInputTokensPerTurn: 100,
  billedOutputTokensPerTurn: 0,
  serializedAssistantTokensPerTurn: 0
});

function scenario(overrides: Partial<ScenarioInput> = {}): ScenarioInput {
  return {
    currentModelId: "openai/custom",
    candidateModelId: "fireworks/glm-5p2",
    branchPrefixTokens: 2_048,
    currentShape: shape(),
    candidateShape: shape(),
    turns: 2,
    tokenAxisMax: 2_000,
    chartBasis: "turns",
    currentHitRate: 1,
    candidateHitRate: 1,
    anthropicWriteMode: "5m",
    ...overrides
  };
}

describe("cache calculator", () => {
  test("estimates Fireworks cached tokens without a documented minimum or rounding increment", () => {
    const model = clonePreset("fireworks/glm-5p2");

    expect(estimateCachedTokens(model, 100)).toBe(100);
    expect(estimateCachedTokens(model, 1_001)).toBe(1_001);
  });

  test("prices GPT-5.6 Sol cache writes on cold requests and fresh warm tails", () => {
    const model = clonePreset("openai/gpt-5.6-sol");
    const cold = costForTurn(model, 2_000, 0, 0, { anthropicWriteMode: "5m" });
    const warm = costForTurn(model, 2_000, 1_536, 0, { anthropicWriteMode: "5m" });
    const belowMinimum = costForTurn(model, 1_000, 0, 0, { anthropicWriteMode: "5m" });

    expect(model.pricing.cacheWrite).toBe(5);
    expect(cold.cacheWriteTokens).toBe(2_000);
    expect(cold.uncachedInputTokens).toBe(0);
    expect(cold.cacheWriteCost).toBeCloseTo((2_000 * 5) / MTOK);

    expect(warm.cachedInputTokens).toBe(1_536);
    expect(warm.cacheWriteTokens).toBe(464);
    expect(warm.uncachedInputTokens).toBe(0);
    expect(warm.cacheReadCost).toBeCloseTo((1_536 * 0.4) / MTOK);
    expect(warm.cacheWriteCost).toBeCloseTo((464 * 5) / MTOK);

    expect(belowMinimum.cacheWriteTokens).toBe(0);
    expect(belowMinimum.uncachedInputTokens).toBe(1_000);
    expect(belowMinimum.inputCost).toBeCloseTo((1_000 * 4) / MTOK);
  });

  test("uses normal input billing when a generic cache-write rate is zero", () => {
    const model = clonePreset("openai/gpt-5.6-sol");
    model.pricing.cacheWrite = 0;

    const cold = costForTurn(model, 2_000, 0, 0, { anthropicWriteMode: "5m" });
    const warm = costForTurn(model, 2_000, 1_536, 0, { anthropicWriteMode: "5m" });

    expect(cold.uncachedInputTokens).toBe(2_000);
    expect(cold.cacheWriteTokens).toBe(0);
    expect(cold.inputCost).toBeCloseTo((2_000 * 5) / MTOK);
    expect(cold.cacheWriteCost).toBe(0);

    expect(warm.cachedInputTokens).toBe(1_536);
    expect(warm.uncachedInputTokens).toBe(464);
    expect(warm.cacheWriteTokens).toBe(0);
    expect(warm.inputCost).toBeCloseTo((464 * 5) / MTOK);
    expect(warm.cacheWriteCost).toBe(0);
  });

  test("prices Fireworks cache reads as discounted input with no cache-write surcharge", () => {
    const model = clonePreset("fireworks/glm-5p2");
    const bucket = costForTurn(model, 1_000, 400, 10, { anthropicWriteMode: "5m" });

    expect(bucket.cachedInputTokens).toBe(400);
    expect(bucket.uncachedInputTokens).toBe(600);
    expect(bucket.cacheWriteTokens).toBe(0);
    expect(bucket.inputCost).toBeCloseTo((600 * model.pricing.input) / MTOK);
    expect(bucket.cacheReadCost).toBeCloseTo((400 * model.pricing.cachedInput) / MTOK);
    expect(bucket.cacheWriteCost).toBe(0);
    expect(bucket.totalCost).toBeCloseTo(
      (600 * model.pricing.input + 400 * model.pricing.cachedInput + 10 * model.pricing.output) / MTOK
    );
  });

  test("uses expected-value branches for request-level hit probability", () => {
    const model = clonePreset("fireworks/glm-5p2");
    const bucket = costForTurn(model, 1_000, 400, 10, { anthropicWriteMode: "5m" }, { hitProbability: 0.25 });
    const hitCost = (600 * model.pricing.input + 400 * model.pricing.cachedInput + 10 * model.pricing.output) / MTOK;
    const missCost = (1_000 * model.pricing.input + 10 * model.pricing.output) / MTOK;

    expect(bucket.cachedInputTokens).toBe(100);
    expect(bucket.uncachedInputTokens).toBe(900);
    expect(bucket.cacheWriteTokens).toBe(0);
    expect(bucket.totalCost).toBeCloseTo(0.25 * hitCost + 0.75 * missCost);
  });

  test("prices Anthropic automatic-cache hits as read prefix plus write tail", () => {
    const model = clonePreset("anthropic/claude-haiku-4-5");
    const bucket = costForTurn(model, 5_000, 4_096, 0, { anthropicWriteMode: "5m" });

    expect(bucket.cachedInputTokens).toBe(4_096);
    expect(bucket.cacheWriteTokens).toBe(904);
    expect(bucket.uncachedInputTokens).toBe(0);
    expect(bucket.cacheReadCost).toBeCloseTo((4_096 * model.pricing.cachedInput) / MTOK);
    expect(bucket.cacheWriteCost).toBeCloseTo((904 * (model.pricing.cacheWrite5m ?? 0)) / MTOK);
  });

  test("prices Anthropic full cache hits without standard input billing", () => {
    const model = clonePreset("anthropic/claude-haiku-4-5");
    const bucket = costForTurn(model, 4_096, 4_096, 100, { anthropicWriteMode: "5m" });

    expect(bucket.cachedInputTokens).toBe(4_096);
    expect(bucket.cacheWriteTokens).toBe(0);
    expect(bucket.uncachedInputTokens).toBe(0);
    expect(bucket.inputCost).toBe(0);
    expect(bucket.cacheReadCost).toBeCloseTo((4_096 * model.pricing.cachedInput) / MTOK);
    expect(bucket.totalCost).toBeCloseTo(
      (4_096 * model.pricing.cachedInput + 100 * model.pricing.output) / MTOK
    );
  });

  test("prices Anthropic no-cache baseline as standard input", () => {
    const model = clonePreset("anthropic/claude-haiku-4-5");
    const bucket = costForTurn(
      model,
      5_000,
      0,
      0,
      { anthropicWriteMode: "5m" },
      { cacheMode: "none", hitProbability: 0 }
    );

    expect(bucket.uncachedInputTokens).toBe(5_000);
    expect(bucket.cachedInputTokens).toBe(0);
    expect(bucket.cacheWriteTokens).toBe(0);
    expect(bucket.inputCost).toBeCloseTo((5_000 * model.pricing.input) / MTOK);
    expect(bucket.totalCost).toBeCloseTo((5_000 * model.pricing.input) / MTOK);
  });

  test("uses expected-value branches for Anthropic hit and miss outcomes", () => {
    const model = clonePreset("anthropic/claude-haiku-4-5");
    const bucket = costForTurn(
      model,
      5_000,
      4_096,
      0,
      { anthropicWriteMode: "5m" },
      { hitProbability: 0.5 }
    );
    const writeRate = model.pricing.cacheWrite5m ?? 0;
    const hitCost = (4_096 * model.pricing.cachedInput + 904 * writeRate) / MTOK;
    const missCost = (5_000 * writeRate) / MTOK;

    expect(bucket.cachedInputTokens).toBe(2_048);
    expect(bucket.cacheWriteTokens).toBe(2_952);
    expect(bucket.uncachedInputTokens).toBe(0);
    expect(bucket.totalCost).toBeCloseTo(0.5 * hitCost + 0.5 * missCost);
  });

  test("keeps a Fireworks current model warm while switching to a non-Fireworks candidate starts cold", () => {
    const result = calculateScenario(
      scenario({
        currentModelId: "fireworks/glm-5p2",
        candidateModelId: "openai/custom",
        branchPrefixTokens: 1_000
      })
    );
    const first = result.points[0];

    expect(first.currentCachedTokens).toBe(1_000);
    expect(first.candidateCachedTokens).toBe(0);
    expect(result.firstTurn.stay.cachedInputTokens).toBe(1_000);
    expect(result.firstTurn.stay.uncachedInputTokens).toBe(100);
    expect(result.firstTurn.switchWarm.cachedInputTokens).toBe(0);
    expect(result.firstTurn.switchWarm.totalCost).toBe(result.firstTurn.switchCold.totalCost);
    expect(result.warnings).toContain("Cross-provider switching is modeled as cold unless directly measured elsewhere.");
  });

  test("starts a Fireworks candidate cold, then warms from its own first request", () => {
    const result = calculateScenario(
      scenario({
        currentModelId: "openai/custom",
        candidateModelId: "fireworks/glm-5p2",
        branchPrefixTokens: 1_000
      })
    );
    const [first, second] = result.points;

    expect(first.candidateCachedTokens).toBe(0);
    expect(first.switchWarmMarginal).toBe(first.switchColdMarginal);

    expect(second.candidateCachedTokens).toBe(1_100);
    expect(second.switchWarmMarginal).toBeLessThan(second.switchColdMarginal);
  });

  test("token-basis switching to Fireworks remains cold when the horizon is one future turn", () => {
    const result = calculateScenario(
      scenario({
        chartBasis: "tokens",
        turns: 1,
        currentModelId: "openai/custom",
        candidateModelId: "fireworks/glm-5p2"
      })
    );

    for (const point of result.points) {
      expect(point.switchWarmCumulative).toBe(point.switchColdCumulative);
    }
  });

  test("uses GPT-6.1 Sol as the incumbent and DeepSeek V4.1 Flash 1017 as the switch candidate", () => {
    expect(defaultModelIdForProvider("openai")).toBe("openai/gpt-6.1-sol");
    expect(defaultModelIdForProvider("anthropic")).toBe("anthropic/claude-fable-5-2");
    expect(defaultModelIdForProvider("fireworks")).toBe("deepseek-ai/DeepSeek-V4.1-Flash-1017");
    expect(defaultModelIdForProvider("meta")).toBe("meta/muse-spark-1.3");
    expect(DEFAULT_SCENARIO.currentModelId).toBe("openai/gpt-6.1-sol");
    expect(DEFAULT_SCENARIO.candidateModelId).toBe("deepseek-ai/DeepSeek-V4.1-Flash-1017");
    expect(DEFAULT_SCENARIO.currentShape).toEqual({
      newInputTokensPerTurn: 1200,
      billedOutputTokensPerTurn: 340,
      serializedAssistantTokensPerTurn: 150
    });
    expect(DEFAULT_SCENARIO.candidateShape).toEqual({
      newInputTokensPerTurn: 1200,
      billedOutputTokensPerTurn: 598,
      serializedAssistantTokensPerTurn: 150
    });
  });

  test("includes Claude Fable 5 pricing and cache threshold", () => {
    const fable = modelById("anthropic/claude-fable-5");

    expect(fable.pricing).toEqual({
      input: 10,
      cachedInput: 1,
      cacheWrite5m: 12.5,
      cacheWrite1h: 20,
      output: 50
    });
    expect(fable.minCacheTokens).toBe(512);
    expect(fable.contextWindow).toBe(1_000_000);
  });

  test("includes Fireworks DeepSeek V4 Flash pricing", () => {
    const flash = modelById("deepseek-ai/DeepSeek-V4-Flash-0731");

    expect(flash.pricing).toEqual({
      input: 0.14,
      cachedInput: 0.028,
      output: 0.28
    });
    expect(flash.contextWindow).toBe(1_000_000);
  });

  test("includes Meta Muse Spark pricing with its benchmark-derived cache prior", () => {
    const muse = modelById("meta/muse-spark-1.2");

    expect(muse.pricing).toEqual({
      input: 1.25,
      cachedInput: 0.15,
      output: 4.25
    });
    expect(muse.contextWindow).toBe(1_048_576);
    expect(defaultCacheHitProbabilityForModel(muse.id)).toBe(0.96);
  });

  test("maps every supported default offering and its calculator-relevant metadata", () => {
    const supportedProviders = new Set<Provider>(["openai", "anthropic", "fireworks", "meta"]);
    for (const catalogModel of routerModelCatalog.models) {
      if (!supportedProviders.has(catalogModel.default_provider as Provider)) continue;
      const defaultMappings = providerModelMappings.provider_model_mappings.filter(
        (mapping) => mapping.model_id === catalogModel.id && mapping.provider === catalogModel.default_provider
      );
      expect(defaultMappings).toHaveLength(1);
      const mapping = defaultMappings[0];
      const provider = catalogModel.default_provider as Provider;
      const preset = modelById(catalogModel.id);
      const listed = modelsForProvider(provider).map((model) => model.id);
      if (catalogModel.deprecated) {
        expect(listed).not.toContain(catalogModel.id);
        expect(modelsForProvider(provider, catalogModel.id).map((model) => model.id)).toContain(catalogModel.id);
      } else {
        expect(listed).toContain(catalogModel.id);
      }
      expect(preset.label).toContain(catalogModel.display_name);
      expect(preset.contextWindow).toBe(mapping.context_window);
      expect(preset.supportedThinkingLevels).toEqual(mapping.supported_thinking_levels);
      expect(preset.defaultThinkingLevel).toBe(mapping.default_thinking_level);
      expect(preset.averageOutputTokens).toEqual(catalogModel.average_output_tokens);
      expect(preset.supportsFastMode).toBe(mapping.supports_fast_mode ?? false);
      expect(preset.pricing).toMatchObject({
        input: mapping.cost.input,
        cachedInput: mapping.cost.cached_input,
        output: mapping.cost.output
      });
      if (provider === "anthropic") {
        expect(preset.pricing.cacheWrite5m).toBe(mapping.cost.cache_write);
      } else {
        expect(preset.pricing.cacheWrite).toBe(mapping.cost.cache_write > 0 ? mapping.cost.cache_write : undefined);
      }
      if (mapping.fast_mode_cost) {
        expect(preset.fastModePricing).toMatchObject({
          input: mapping.fast_mode_cost.input,
          cachedInput: mapping.fast_mode_cost.cached_input,
          output: mapping.fast_mode_cost.output
        });
        if (provider === "anthropic") {
          expect(preset.fastModePricing?.cacheWrite5m).toBe(mapping.fast_mode_cost.cache_write);
        } else {
          expect(preset.fastModePricing?.cacheWrite).toBe(
            mapping.fast_mode_cost.cache_write > 0 ? mapping.fast_mode_cost.cache_write : undefined
          );
        }
      } else {
        expect(preset.fastModePricing).toBeUndefined();
      }
    }
  });

  test("restores GPT-5.6 Sol, Terra, and Luna with thinking and fast-mode data", () => {
    const sol = modelById("openai/gpt-5.6-sol");
    const terra = modelById("openai/gpt-5.6-terra");
    const luna = modelById("openai/gpt-5.6-luna");

    expect(sol.supportedThinkingLevels).toEqual(["off", "low", "medium", "high", "xhigh", "max"]);
    expect(sol.averageOutputTokens.medium).toBe(340);
    expect(sol.pricing).toEqual({ input: 4, output: 20, cachedInput: 0.4, cacheWrite: 5 });
    expect(pricingForModel(sol.id, true)).toEqual({ input: 8, output: 40, cachedInput: 0.8, cacheWrite: 10 });
    expect(terra.pricing).toEqual({ input: 2, cachedInput: 0.2, output: 12, cacheWrite: 2.5 });
    expect(luna.pricing).toEqual({ input: 0.2, cachedInput: 0.02, output: 1.2, cacheWrite: 0.25 });
  });

  test("keeps canonical catalog IDs while accepting legacy Fireworks embed IDs", () => {
    expect(modelById("fireworks/glm-5p2").id).toBe("zai-org/GLM-5.2");
    expect(modelById("fireworks/deepseek-v4-pro").id).toBe("deepseek-ai/DeepSeek-V4-Pro-0813");
    expect(modelById("fireworks/deepseek-ai/DeepSeek-V4-Pro").id).toBe(
      "deepseek-ai/DeepSeek-V4-Pro-0813"
    );
    expect(modelById("fireworks/deepseek-v4-flash").id).toBe(
      "deepseek-ai/DeepSeek-V4-Flash-0731"
    );
    expect(modelById("meta/muse-spark-1.1").id).toBe("meta/muse-spark-1.2");
  });

  test("rejects Fast Mode for models without catalog Fast Mode pricing", () => {
    expect(() => pricingForModel("zai-org/GLM-5.2", true)).toThrow("does not support Fast Mode");
  });

  test("fails explicitly for unknown model IDs", () => {
    expect(() => modelById("openai/not-a-real-model")).toThrow("Unknown model preset");
  });

  test("warns using model-specific cache minimums", () => {
    const result = calculateScenario(
      scenario({
        currentModelId: "anthropic/claude-haiku-4-5",
        candidateModelId: "anthropic/claude-fable-5",
        branchPrefixTokens: 2_048
      })
    );

    expect(result.warnings).toContain(
      "Branch prefix is below Anthropic Claude Haiku 4.5's 4.1K cache minimum."
    );
    expect(result.warnings).not.toContain(
      "Branch prefix is below Anthropic Claude Fable 5's 512 cache minimum."
    );
  });
});
