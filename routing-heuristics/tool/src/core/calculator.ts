import { clonePreset, defaultCacheHitProbabilityForModel } from "./pricing";
import type {
  CostBucket,
  CurvePoint,
  CurveResult,
  ModelPreset,
  ScenarioInput,
  ScenarioPricingOverrides
} from "./types";

const MTOK = 1_000_000;
const OPENAI_MIN_CACHE_TOKENS = 1024;
const OPENAI_CACHE_INCREMENT_TOKENS = 128;

export const DEFAULT_SCENARIO: ScenarioInput = {
  currentModelId: "openai/gpt-5.4",
  candidateModelId: "anthropic/claude-sonnet-4-6",
  stablePrefixTokens: 48000,
  newInputTokensPerTurn: 1200,
  outputTokensPerTurn: 1800,
  assistantTokensPerTurn: 1800,
  turns: 12,
  currentHitRate: defaultCacheHitProbabilityForModel("openai/gpt-5.4"),
  candidateHitRate: defaultCacheHitProbabilityForModel("anthropic/claude-sonnet-4-6"),
  cacheExpiresAfterTurn: null,
  anthropicWriteMode: "5m"
};

export function calculateScenario(input: ScenarioInput, overrides: ScenarioPricingOverrides = {}): CurveResult {
  const currentModel = clonePreset(input.currentModelId);
  const candidateModel = clonePreset(input.candidateModelId);
  if (overrides.currentPricing) currentModel.pricing = { ...overrides.currentPricing };
  if (overrides.candidatePricing) candidateModel.pricing = { ...overrides.candidatePricing };
  const turns = clampInt(input.turns, 1, 48);

  const points: CurvePoint[] = [];
  let stayCumulative = 0;
  let switchColdCumulative = 0;
  let switchWarmCumulative = 0;
  let noCacheCumulative = 0;
  let partialHitCumulative = 0;
  let firstTurn: CurveResult["firstTurn"] | null = null;

  for (let turn = 1; turn <= turns; turn += 1) {
    const inputTokens = requestInputTokens(input, turn);
    const reusablePrefixTokens = reusablePrefixFromPriorRequests(input, turn);
    const stayHitRate = cacheStillAlive(input, turn) ? input.currentHitRate : 0;
    const candidateHitRate = cacheStillAlive(input, turn) ? input.candidateHitRate : 0;

    const stayCached = estimateCachedTokens(currentModel, reusablePrefixTokens, stayHitRate);
    const switchColdCached = 0;
    const switchWarmCached = estimateCachedTokens(
      candidateModel,
      turn === 1 ? 0 : reusablePrefixTokens,
      turn === 1 ? 0 : candidateHitRate
    );
    const partialHitCached = estimateCachedTokens(
      candidateModel,
      reusablePrefixTokens,
      candidateHitRate * 0.5
    );

    const stay = costForTurn(currentModel, inputTokens, stayCached, input.outputTokensPerTurn, input);
    const switchCold = costForTurn(
      candidateModel,
      inputTokens,
      switchColdCached,
      input.outputTokensPerTurn,
      input
    );
    const switchWarm = costForTurn(
      candidateModel,
      inputTokens,
      switchWarmCached,
      input.outputTokensPerTurn,
      input
    );
    const noCache = costForTurn(currentModel, inputTokens, 0, input.outputTokensPerTurn, input);
    const partialHit = costForTurn(
      candidateModel,
      inputTokens,
      partialHitCached,
      input.outputTokensPerTurn,
      input
    );

    stayCumulative += stay.totalCost;
    switchColdCumulative += switchCold.totalCost;
    switchWarmCumulative += switchWarm.totalCost;
    noCacheCumulative += noCache.totalCost;
    partialHitCumulative += partialHit.totalCost;

    if (turn === 1) {
      firstTurn = { stay, switchCold, switchWarm, noCache, partialHit };
    }

    points.push({
      turn,
      inputTokens,
      cachedTokens: stayCached,
      stayMarginal: stay.totalCost,
      switchColdMarginal: switchCold.totalCost,
      switchWarmMarginal: switchWarm.totalCost,
      noCacheMarginal: noCache.totalCost,
      partialHitMarginal: partialHit.totalCost,
      stayCumulative,
      switchColdCumulative,
      switchWarmCumulative,
      noCacheCumulative,
      partialHitCumulative
    });
  }

  return {
    points,
    breakEvenTurn: points.find((point) => point.switchWarmCumulative < point.stayCumulative)?.turn ?? null,
    currentModel,
    candidateModel,
    firstTurn: firstTurn ?? {
      stay: emptyBucket(),
      switchCold: emptyBucket(),
      switchWarm: emptyBucket(),
      noCache: emptyBucket(),
      partialHit: emptyBucket()
    },
    warnings: warningsFor(input, currentModel, candidateModel)
  };
}

function requestInputTokens(input: ScenarioInput, turn: number): number {
  const completedPriorTurns = Math.max(0, turn - 1);
  return (
    input.stablePrefixTokens +
    turn * input.newInputTokensPerTurn +
    completedPriorTurns * input.assistantTokensPerTurn
  );
}

function reusablePrefixFromPriorRequests(input: ScenarioInput, turn: number): number {
  if (turn === 1) return input.stablePrefixTokens;

  // A provider can only reuse prefixes that appeared in an earlier request input.
  // The immediately previous assistant output is in the current request, but was not in the prior request input.
  const priorRequestInputs = turn - 1;
  const priorRequestOutputsIncluded = Math.max(0, turn - 2);
  return (
    input.stablePrefixTokens +
    priorRequestInputs * input.newInputTokensPerTurn +
    priorRequestOutputsIncluded * input.assistantTokensPerTurn
  );
}

export function estimateCachedTokens(model: ModelPreset, prefixTokens: number, hitProbability: number): number {
  if (prefixTokens <= 0 || hitProbability <= 0) return 0;

  if (model.provider === "openai") {
    if (prefixTokens < OPENAI_MIN_CACHE_TOKENS) return 0;
    const rounded =
      OPENAI_MIN_CACHE_TOKENS +
      Math.floor((prefixTokens - OPENAI_MIN_CACHE_TOKENS) / OPENAI_CACHE_INCREMENT_TOKENS) *
        OPENAI_CACHE_INCREMENT_TOKENS;
    return Math.floor(rounded * clamp(hitProbability, 0, 1));
  }

  if (model.provider === "anthropic") {
    const min = model.minCacheTokens ?? OPENAI_MIN_CACHE_TOKENS;
    if (prefixTokens < min) return 0;
    return Math.floor(prefixTokens * clamp(hitProbability, 0, 1));
  }

  return Math.floor(prefixTokens * clamp(hitProbability, 0, 1));
}

export function costForTurn(
  model: ModelPreset,
  inputTokens: number,
  cachedTokens: number,
  outputTokens: number,
  scenario: Pick<ScenarioInput, "anthropicWriteMode">
): CostBucket {
  const boundedCached = Math.min(Math.max(0, Math.floor(cachedTokens)), Math.max(0, inputTokens));
  const uncachedInputTokens = Math.max(0, Math.floor(inputTokens - boundedCached));
  const outputTokenCount = Math.max(0, Math.floor(outputTokens));
  const cacheReadCost = (boundedCached * model.pricing.cachedInput) / MTOK;
  const outputCost = (outputTokenCount * model.pricing.output) / MTOK;

  if (model.provider === "anthropic") {
    const writeRate =
      scenario.anthropicWriteMode === "1h"
        ? model.pricing.cacheWrite1h ?? model.pricing.input
        : model.pricing.cacheWrite5m ?? model.pricing.input;
    const cacheWriteTokens = uncachedInputTokens;
    const cacheWriteCost = (cacheWriteTokens * writeRate) / MTOK;
    return {
      uncachedInputTokens: 0,
      cachedInputTokens: boundedCached,
      cacheWriteTokens,
      outputTokens: outputTokenCount,
      inputCost: 0,
      cacheReadCost,
      cacheWriteCost,
      outputCost,
      totalCost: cacheReadCost + cacheWriteCost + outputCost
    };
  }

  const inputCost = (uncachedInputTokens * model.pricing.input) / MTOK;
  return {
    uncachedInputTokens,
    cachedInputTokens: boundedCached,
    cacheWriteTokens: 0,
    outputTokens: outputTokenCount,
    inputCost,
    cacheReadCost,
    cacheWriteCost: 0,
    outputCost,
    totalCost: inputCost + cacheReadCost + outputCost
  };
}

export function formatUsd(value: number): string {
  if (value < 0.01) return `$${value.toFixed(4)}`;
  if (value < 1) return `$${value.toFixed(3)}`;
  return `$${value.toFixed(2)}`;
}

export function formatTokens(value: number): string {
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(2)}M`;
  if (value >= 1000) return `${(value / 1000).toFixed(1)}K`;
  return `${Math.round(value).toLocaleString()}`;
}

function cacheStillAlive(input: ScenarioInput, turn: number): boolean {
  return input.cacheExpiresAfterTurn === null || turn <= input.cacheExpiresAfterTurn;
}

function warningsFor(input: ScenarioInput, currentModel: ModelPreset, candidateModel: ModelPreset): string[] {
  const warnings: string[] = [];
  if (currentModel.provider !== candidateModel.provider) {
    warnings.push("Cross-provider switching is modeled as cold unless telemetry proves otherwise.");
  }
  if (currentModel.id !== candidateModel.id) {
    warnings.push("Cross-model cache portability is not documented. Candidate warm curves assume future warming only.");
  }
  if (currentModel.provider === "baseten" || candidateModel.provider === "baseten") {
    warnings.push("Baseten cache mechanics are not fully documented. Cache hit probabilities are assumptions.");
  }
  if (currentModel.provider === "openai" || candidateModel.provider === "openai") {
    warnings.push("OpenAI estimates assume prompt_cache_key is set correctly; cache reads remain best-effort and count toward TPM rate limits.");
  }
  if (input.stablePrefixTokens < 1024) {
    warnings.push("The stable prefix is below common cache minimums. Most providers will show little or no cache benefit.");
  }
  return warnings;
}

function emptyBucket(): CostBucket {
  return {
    uncachedInputTokens: 0,
    cachedInputTokens: 0,
    cacheWriteTokens: 0,
    outputTokens: 0,
    inputCost: 0,
    cacheReadCost: 0,
    cacheWriteCost: 0,
    outputCost: 0,
    totalCost: 0
  };
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, Number.isFinite(value) ? value : min));
}

function clampInt(value: number, min: number, max: number): number {
  return Math.round(clamp(value, min, max));
}
