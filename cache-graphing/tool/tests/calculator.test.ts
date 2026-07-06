import { describe, expect, test } from "bun:test";

import { calculateScenario, costForTurn, DEFAULT_SCENARIO, estimateCachedTokens } from "../src/core/calculator";
import { clonePreset, defaultModelIdForProvider, modelById } from "../src/core/pricing";
import type { ScenarioInput, TokenShape } from "../src/core/types";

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

describe("Fireworks cache calculus", () => {
  test("estimates Fireworks cached tokens without a documented minimum or rounding increment", () => {
    const model = clonePreset("fireworks/glm-5p2");

    expect(estimateCachedTokens(model, 100)).toBe(100);
    expect(estimateCachedTokens(model, 1_001)).toBe(1_001);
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

  test("uses requested provider defaults", () => {
    expect(defaultModelIdForProvider("openai")).toBe("openai/gpt-5.5");
    expect(defaultModelIdForProvider("anthropic")).toBe("anthropic/claude-fable-5");
    expect(defaultModelIdForProvider("fireworks")).toBe("fireworks/glm-5p2");
    expect(DEFAULT_SCENARIO.currentModelId).toBe("openai/gpt-5.5");
    expect(DEFAULT_SCENARIO.candidateModelId).toBe("anthropic/claude-fable-5");
    expect(DEFAULT_SCENARIO.currentShape).toEqual({
      newInputTokensPerTurn: 1200,
      billedOutputTokensPerTurn: 300,
      serializedAssistantTokensPerTurn: 150
    });
    expect(DEFAULT_SCENARIO.candidateShape).toEqual(DEFAULT_SCENARIO.currentShape);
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
    const flash = modelById("fireworks/deepseek-v4-flash");

    expect(flash.pricing).toEqual({
      input: 0.14,
      cachedInput: 0.028,
      output: 0.28
    });
    expect(flash.contextWindow).toBe(1_040_000);
  });

  test("fails explicitly for unknown model IDs", () => {
    expect(() => modelById("openai/not-a-real-model")).toThrow("Unknown model preset");
  });

  test("warns using model-specific cache minimums", () => {
    const result = calculateScenario(
      scenario({
        currentModelId: "anthropic/claude-haiku-4-5",
        candidateModelId: "anthropic/claude-sonnet-4-6",
        branchPrefixTokens: 2_048
      })
    );

    expect(result.warnings).toContain(
      "Branch prefix is below Anthropic Claude Haiku 4.5's 4.1K cache minimum."
    );
    expect(result.warnings).not.toContain(
      "Branch prefix is below Anthropic Claude Sonnet 4.6's 1.0K cache minimum."
    );
  });
});
