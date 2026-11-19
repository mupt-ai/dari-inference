import { clonePreset, defaultCacheHitProbabilityForModel, modelById } from "./pricing";
import type {
  CostBucket,
  CurvePoint,
  CurveResult,
  ModelPreset,
  ScenarioInput,
  ScenarioPricingOverrides,
  TokenWinRange,
  TokenShape
} from "./types";

const MTOK = 1_000_000;
const OPENAI_MIN_CACHE_TOKENS = 1024;
const OPENAI_CACHE_INCREMENT_TOKENS = 128;
const TOKEN_AXIS_TARGET_POINTS = 241;
const TOKEN_AXIS_MAX_PROVIDER_POINTS = 1400;

const DEFAULT_CURRENT_MODEL_ID = "openai/gpt-6.2-sol";
const DEFAULT_CANDIDATE_MODEL_ID = "deepseek-ai/DeepSeek-V4.1-Flash-1017";
const DEFAULT_CURRENT_MODEL = modelById(DEFAULT_CURRENT_MODEL_ID);
const DEFAULT_CANDIDATE_MODEL = modelById(DEFAULT_CANDIDATE_MODEL_ID);

export const DEFAULT_SCENARIO: ScenarioInput = {
  currentModelId: DEFAULT_CURRENT_MODEL_ID,
  candidateModelId: DEFAULT_CANDIDATE_MODEL_ID,
  branchPrefixTokens: 48000,
  currentShape: {
    newInputTokensPerTurn: 1200,
    billedOutputTokensPerTurn:
      DEFAULT_CURRENT_MODEL.averageOutputTokens[DEFAULT_CURRENT_MODEL.defaultThinkingLevel] ?? 300,
    serializedAssistantTokensPerTurn: 150
  },
  candidateShape: {
    newInputTokensPerTurn: 1200,
    billedOutputTokensPerTurn:
      DEFAULT_CANDIDATE_MODEL.averageOutputTokens[DEFAULT_CANDIDATE_MODEL.defaultThinkingLevel] ?? 300,
    serializedAssistantTokensPerTurn: 150
  },
  turns: 12,
  tokenAxisMax: 80000,
  chartBasis: "turns",
  currentHitRate: defaultCacheHitProbabilityForModel(DEFAULT_CURRENT_MODEL_ID),
  candidateHitRate: defaultCacheHitProbabilityForModel(DEFAULT_CANDIDATE_MODEL_ID),
  anthropicWriteMode: "5m"
};

type PointBuckets = {
  stay: CostBucket;
  switchCold: CostBucket;
  switchWarm: CostBucket;
  noCache: CostBucket;
};

type CacheMode = "attempt" | "none";

export function calculateScenario(input: ScenarioInput, overrides: ScenarioPricingOverrides = {}): CurveResult {
  const currentModel = clonePreset(input.currentModelId);
  const candidateModel = clonePreset(input.candidateModelId);
  if (overrides.currentPricing) currentModel.pricing = { ...overrides.currentPricing };
  if (overrides.candidatePricing) candidateModel.pricing = { ...overrides.candidatePricing };

  return input.chartBasis === "tokens"
    ? calculateByTokens(input, currentModel, candidateModel)
    : calculateByTurns(input, currentModel, candidateModel);
}

function calculateByTurns(input: ScenarioInput, currentModel: ModelPreset, candidateModel: ModelPreset): CurveResult {
  const turns = clampInt(input.turns, 1, 1000);
  const branchPrefixTokens = Math.max(0, Math.floor(input.branchPrefixTokens));
  const points: CurvePoint[] = [];
  let totals = emptyTotals();
  let firstTurn: PointBuckets | null = null;

  for (let turn = 1; turn <= turns; turn += 1) {
    const currentInputTokens = requestInputTokens(input.currentShape, branchPrefixTokens, turn);
    const candidateInputTokens = requestInputTokens(input.candidateShape, branchPrefixTokens, turn);
    const currentReusablePrefixTokens = reusablePrefixFromPriorRequests(input.currentShape, branchPrefixTokens, turn);
    const candidateReusablePrefixTokens = reusablePrefixFromPriorRequests(
      input.candidateShape,
      branchPrefixTokens,
      turn
    );

    const currentCacheableTokens = estimateCachedTokens(currentModel, currentReusablePrefixTokens);
    const candidateCacheableTokens =
      turn === 1 ? 0 : estimateCachedTokens(candidateModel, candidateReusablePrefixTokens);

    const buckets = bucketsForPoint({
      input,
      currentModel,
      candidateModel,
      currentInputTokens,
      candidateInputTokens,
      currentCacheableTokens,
      candidateCacheableTokens,
      candidateHitRate: turn === 1 ? 0 : input.candidateHitRate,
      currentOutputTokens: input.currentShape.billedOutputTokensPerTurn,
      candidateOutputTokens: input.candidateShape.billedOutputTokensPerTurn
    });

    totals = addBuckets(totals, buckets);
    if (turn === 1) firstTurn = buckets;

    points.push({
      x: turn,
      turn,
      tokenCount: 0,
      currentInputTokens,
      candidateInputTokens,
      currentCachedTokens: expectedCachedTokens(currentCacheableTokens, input.currentHitRate),
      candidateCachedTokens: expectedCachedTokens(candidateCacheableTokens, turn === 1 ? 0 : input.candidateHitRate),
      ...marginalsFromBuckets(buckets),
      ...totals
    });
  }

  return resultFor({
    input,
    currentModel,
    candidateModel,
    points,
    firstTurn: firstTurn ?? emptyPointBuckets(),
    chartBasis: "turns",
    xAxisLabel: "Future Turn",
    xValueLabel: "Turn",
    yAxisLabel: "Cumulative Cost"
  });
}

function calculateByTokens(input: ScenarioInput, currentModel: ModelPreset, candidateModel: ModelPreset): CurveResult {
  const maxTokens = clampInt(input.tokenAxisMax, 1, 2_000_000);
  const turns = clampInt(input.turns, 1, 1000);
  const points: CurvePoint[] = [];
  let referenceBuckets = emptyPointBuckets();

  for (const tokenCount of tokenAxisPoints(maxTokens, currentModel, candidateModel)) {
    const startingCurrentCachedTokens = expectedCachedTokens(
      estimateCachedTokens(currentModel, tokenCount),
      input.currentHitRate
    );
    let totals = emptyTotals();
    let cumulativeBuckets = emptyPointBuckets();

    for (let turn = 1; turn <= turns; turn += 1) {
      const currentInputTokens = requestInputTokens(input.currentShape, tokenCount, turn);
      const candidateInputTokens = requestInputTokens(input.candidateShape, tokenCount, turn);
      const currentReusablePrefixTokens = reusablePrefixFromPriorRequests(input.currentShape, tokenCount, turn);
      const candidateReusablePrefixTokens = reusablePrefixFromPriorRequests(input.candidateShape, tokenCount, turn);

      const currentCacheableTokens = estimateCachedTokens(currentModel, currentReusablePrefixTokens);
      const candidateCacheableTokens =
        turn === 1 ? 0 : estimateCachedTokens(candidateModel, candidateReusablePrefixTokens);

      const buckets = bucketsForPoint({
        input,
        currentModel,
        candidateModel,
        currentInputTokens,
        candidateInputTokens,
        currentCacheableTokens,
        candidateCacheableTokens,
        candidateHitRate: turn === 1 ? 0 : input.candidateHitRate,
        currentOutputTokens: input.currentShape.billedOutputTokensPerTurn,
        candidateOutputTokens: input.candidateShape.billedOutputTokensPerTurn
      });

      totals = addBuckets(totals, buckets);
      cumulativeBuckets = addPointBuckets(cumulativeBuckets, buckets);
    }
    referenceBuckets = cumulativeBuckets;

    points.push({
      x: tokenCount,
      turn: turns,
      tokenCount,
      currentInputTokens: tokenCount,
      candidateInputTokens: tokenCount,
      currentCachedTokens: startingCurrentCachedTokens,
      candidateCachedTokens: 0,
      ...marginalsFromBuckets(cumulativeBuckets),
      ...totals
    });
  }

  return resultFor({
    input,
    currentModel,
    candidateModel,
    points,
    firstTurn: referenceBuckets,
    chartBasis: "tokens",
    xAxisLabel: "Reusable Prefix Tokens",
    xValueLabel: "Tokens",
    yAxisLabel: "Cumulative Cost"
  });
}

function bucketsForPoint(args: {
  input: ScenarioInput;
  currentModel: ModelPreset;
  candidateModel: ModelPreset;
  currentInputTokens: number;
  candidateInputTokens: number;
  currentCacheableTokens: number;
  candidateCacheableTokens: number;
  candidateHitRate: number;
  currentOutputTokens: number;
  candidateOutputTokens: number;
}): PointBuckets {
  return {
    stay: costForTurn(
      args.currentModel,
      args.currentInputTokens,
      args.currentCacheableTokens,
      args.currentOutputTokens,
      args.input,
      { hitProbability: args.input.currentHitRate }
    ),
    switchCold: costForTurn(
      args.candidateModel,
      args.candidateInputTokens,
      0,
      args.candidateOutputTokens,
      args.input,
      { hitProbability: 0 }
    ),
    switchWarm: costForTurn(
      args.candidateModel,
      args.candidateInputTokens,
      args.candidateCacheableTokens,
      args.candidateOutputTokens,
      args.input,
      { hitProbability: args.candidateHitRate }
    ),
    noCache: costForTurn(
      args.currentModel,
      args.currentInputTokens,
      0,
      args.currentOutputTokens,
      args.input,
      { cacheMode: "none", hitProbability: 0 }
    )
  };
}

function resultFor(args: {
  input: ScenarioInput;
  currentModel: ModelPreset;
  candidateModel: ModelPreset;
  points: CurvePoint[];
  firstTurn: PointBuckets;
  chartBasis: ScenarioInput["chartBasis"];
  xAxisLabel: string;
  xValueLabel: string;
  yAxisLabel: string;
}): CurveResult {
  const breakEven = args.chartBasis === "turns" ? firstSwitchWinPoint(args.points) : null;
  const tokenWinRanges = args.chartBasis === "tokens" ? switchWinRanges(args.points) : [];
  const tokenWinAll = args.chartBasis === "tokens" && coversFullTokenDomain(tokenWinRanges, args.points);
  return {
    points: args.points,
    chartBasis: args.chartBasis,
    xAxisLabel: args.xAxisLabel,
    xValueLabel: args.xValueLabel,
    yAxisLabel: args.yAxisLabel,
    breakEvenX: breakEven?.x ?? null,
    breakEvenTurn: args.chartBasis === "turns" ? breakEven?.turn ?? null : null,
    breakEvenLabel: breakEven ? formatBreakEvenLabel(args.chartBasis, breakEven) : null,
    tokenWinRanges,
    tokenWinLabel: args.chartBasis === "tokens" ? formatTokenWinRanges(tokenWinRanges, tokenWinAll) : null,
    tokenWinAll,
    currentModel: args.currentModel,
    candidateModel: args.candidateModel,
    firstTurn: args.firstTurn,
    warnings: warningsFor(args.input, args.currentModel, args.candidateModel)
  };
}

function firstSwitchWinPoint(points: CurvePoint[]): CurvePoint | null {
  return points.find((point) => point.switchWarmCumulative < point.stayCumulative) ?? null;
}

function switchWinRanges(points: CurvePoint[]): TokenWinRange[] {
  if (points.length === 0) return [];
  if (points.length === 1) {
    return switchDelta(points[0]) < 0 ? [{ start: points[0].x, end: points[0].x }] : [];
  }

  const ranges: TokenWinRange[] = [];
  let activeStart: number | null = null;

  for (let index = 0; index < points.length - 1; index += 1) {
    const left = points[index];
    const right = points[index + 1];
    const leftDelta = switchDelta(left);
    const rightDelta = switchDelta(right);
    const leftWins = leftDelta < 0;
    const rightWins = rightDelta < 0;

    if (leftWins && activeStart === null) activeStart = left.x;

    if (leftWins && rightWins) {
      continue;
    }

    // Use sampled boundaries rather than interpolating. Provider cache minimums
    // and OpenAI's 128-token increments can make deltas discontinuous.
    if (leftWins && !rightWins) {
      ranges.push({ start: activeStart ?? left.x, end: left.x });
      activeStart = null;
    } else if (!leftWins && rightWins) {
      activeStart = right.x;
    }
  }

  const final = points[points.length - 1];
  if (switchDelta(final) < 0) {
    ranges.push({ start: activeStart ?? final.x, end: final.x });
  }

  return mergeTokenRanges(ranges);
}

function switchDelta(point: CurvePoint): number {
  return point.switchWarmCumulative - point.stayCumulative;
}

function mergeTokenRanges(ranges: TokenWinRange[]): TokenWinRange[] {
  const merged: TokenWinRange[] = [];
  for (const range of ranges) {
    if (range.end < range.start) continue;
    const previous = merged[merged.length - 1];
    if (previous && range.start <= previous.end) {
      previous.end = Math.max(previous.end, range.end);
    } else {
      merged.push({ ...range });
    }
  }
  return merged;
}

function coversFullTokenDomain(ranges: TokenWinRange[], points: CurvePoint[]): boolean {
  if (ranges.length !== 1 || points.length === 0) return false;
  const first = points[0].x;
  const last = points[points.length - 1].x;
  return ranges[0].start <= first && ranges[0].end >= last;
}

function formatTokenWinRanges(ranges: TokenWinRange[], all: boolean): string | null {
  if (all) return "All Prefix Sizes";
  if (ranges.length === 0) return null;
  return ranges.map((range) => `${formatTokens(range.start)}-${formatTokens(range.end)}`).join(", ");
}

function requestInputTokens(shape: TokenShape, branchPrefixTokens: number, turn: number): number {
  const completedPriorTurns = Math.max(0, turn - 1);
  return (
    branchPrefixTokens +
    turn * shape.newInputTokensPerTurn +
    completedPriorTurns * shape.serializedAssistantTokensPerTurn
  );
}

function reusablePrefixFromPriorRequests(shape: TokenShape, branchPrefixTokens: number, turn: number): number {
  if (turn === 1) return branchPrefixTokens;

  // A provider can only reuse prefixes that appeared in an earlier request input.
  // The immediately previous assistant output is in the current request, but was not in the prior request input.
  const priorRequestInputs = turn - 1;
  const priorRequestOutputsIncluded = Math.max(0, turn - 2);
  return (
    branchPrefixTokens +
    priorRequestInputs * shape.newInputTokensPerTurn +
    priorRequestOutputsIncluded * shape.serializedAssistantTokensPerTurn
  );
}

function tokenAxisPoints(maxTokens: number, currentModel: ModelPreset, candidateModel: ModelPreset): number[] {
  const points = new Set<number>();
  addTokenPoint(points, 0, maxTokens);
  addTokenPoint(points, maxTokens, maxTokens);

  for (let index = 0; index < TOKEN_AXIS_TARGET_POINTS; index += 1) {
    addTokenPoint(points, Math.round((maxTokens * index) / (TOKEN_AXIS_TARGET_POINTS - 1)), maxTokens);
  }

  addProviderCacheBoundaries(points, currentModel, maxTokens);
  addProviderCacheBoundaries(points, candidateModel, maxTokens);

  return [...points].sort((a, b) => a - b);
}

function addProviderCacheBoundaries(points: Set<number>, model: ModelPreset, maxTokens: number): void {
  const min = providerMinCacheTokens(model);
  if (min > 0) {
    addTokenPoint(points, min - 1, maxTokens);
    addTokenPoint(points, min, maxTokens);
    addTokenPoint(points, min + 1, maxTokens);
  }

  if (model.provider !== "openai") return;
  const incrementMultiplier = Math.max(
    1,
    Math.ceil(maxTokens / (OPENAI_CACHE_INCREMENT_TOKENS * TOKEN_AXIS_MAX_PROVIDER_POINTS))
  );
  const increment = OPENAI_CACHE_INCREMENT_TOKENS * incrementMultiplier;
  for (let token = OPENAI_MIN_CACHE_TOKENS; token <= maxTokens; token += increment) {
    addTokenPoint(points, token, maxTokens);
  }
}

function providerMinCacheTokens(model: ModelPreset): number {
  if (model.provider === "openai") return OPENAI_MIN_CACHE_TOKENS;
  if (model.provider === "anthropic") return model.minCacheTokens ?? OPENAI_MIN_CACHE_TOKENS;
  return model.minCacheTokens ?? 0;
}

function addTokenPoint(points: Set<number>, token: number, maxTokens: number): void {
  if (!Number.isFinite(token)) return;
  points.add(clampInt(token, 0, maxTokens));
}

export function estimateCachedTokens(model: ModelPreset, prefixTokens: number): number {
  if (prefixTokens <= 0) return 0;

  if (model.provider === "openai") {
    if (prefixTokens < OPENAI_MIN_CACHE_TOKENS) return 0;
    const rounded =
      OPENAI_MIN_CACHE_TOKENS +
      Math.floor((prefixTokens - OPENAI_MIN_CACHE_TOKENS) / OPENAI_CACHE_INCREMENT_TOKENS) *
        OPENAI_CACHE_INCREMENT_TOKENS;
    return rounded;
  }

  if (model.provider === "anthropic") {
    const min = model.minCacheTokens ?? OPENAI_MIN_CACHE_TOKENS;
    if (prefixTokens < min) return 0;
    return Math.floor(prefixTokens);
  }

  return Math.floor(prefixTokens);
}

function expectedCachedTokens(cacheableTokens: number, hitProbability: number): number {
  return cacheableTokens * clamp(hitProbability, 0, 1);
}

export function costForTurn(
  model: ModelPreset,
  inputTokens: number,
  cacheablePrefixTokens: number,
  outputTokens: number,
  scenario: Pick<ScenarioInput, "anthropicWriteMode">,
  options: { cacheMode?: CacheMode; hitProbability?: number } = {}
): CostBucket {
  const cacheMode = options.cacheMode ?? "attempt";
  if (cacheMode === "none") {
    return deterministicCostForTurn(model, inputTokens, 0, outputTokens, scenario, "none", false);
  }

  const hitProbability = clamp(options.hitProbability ?? 1, 0, 1);
  const fullHitCachedTokens = Math.min(
    estimateCachedTokens(model, cacheablePrefixTokens),
    Math.max(0, Math.floor(inputTokens))
  );
  const hitBucket = deterministicCostForTurn(
    model,
    inputTokens,
    fullHitCachedTokens,
    outputTokens,
    scenario,
    "attempt",
    fullHitCachedTokens > 0
  );
  const missBucket = deterministicCostForTurn(model, inputTokens, 0, outputTokens, scenario, "attempt", false);

  if (hitProbability <= 0 || fullHitCachedTokens <= 0) return missBucket;
  if (hitProbability >= 1) return hitBucket;
  return weightedCostBucket(hitBucket, hitProbability, missBucket, 1 - hitProbability);
}

function deterministicCostForTurn(
  model: ModelPreset,
  inputTokens: number,
  cachedTokens: number,
  outputTokens: number,
  scenario: Pick<ScenarioInput, "anthropicWriteMode">,
  cacheMode: CacheMode,
  hit: boolean
): CostBucket {
  const inputTokenCount = Math.max(0, Math.floor(inputTokens));
  const boundedCached = Math.min(Math.max(0, Math.floor(cachedTokens)), inputTokenCount);
  const outputTokenCount = Math.max(0, Math.floor(outputTokens));
  const cacheReadCost = (boundedCached * model.pricing.cachedInput) / MTOK;
  const outputCost = (outputTokenCount * model.pricing.output) / MTOK;

  if (cacheMode === "none") {
    const inputCost = (inputTokenCount * model.pricing.input) / MTOK;
    return {
      uncachedInputTokens: inputTokenCount,
      cachedInputTokens: 0,
      cacheWriteTokens: 0,
      outputTokens: outputTokenCount,
      inputCost,
      cacheReadCost: 0,
      cacheWriteCost: 0,
      outputCost,
      totalCost: inputCost + outputCost
    };
  }

  const writeRate = cacheWriteRate(model, scenario);
  if (writeRate !== undefined) {
    const min = providerMinCacheTokens(model);
    const cacheWriteTokens =
      hit && boundedCached > 0
        ? Math.max(0, inputTokenCount - boundedCached)
        : inputTokenCount >= min
          ? inputTokenCount
          : 0;
    const uncachedInputTokens = boundedCached > 0 || cacheWriteTokens > 0 ? 0 : inputTokenCount;
    const inputCost = (uncachedInputTokens * model.pricing.input) / MTOK;
    const cacheWriteCost = (cacheWriteTokens * writeRate) / MTOK;
    return {
      uncachedInputTokens,
      cachedInputTokens: boundedCached,
      cacheWriteTokens,
      outputTokens: outputTokenCount,
      inputCost,
      cacheReadCost,
      cacheWriteCost,
      outputCost,
      totalCost: inputCost + cacheReadCost + cacheWriteCost + outputCost
    };
  }

  const uncachedInputTokens = Math.max(0, inputTokenCount - boundedCached);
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

function cacheWriteRate(
  model: ModelPreset,
  scenario: Pick<ScenarioInput, "anthropicWriteMode">
): number | undefined {
  const rate =
    model.provider !== "anthropic"
      ? model.pricing.cacheWrite
      : scenario.anthropicWriteMode === "1h"
        ? model.pricing.cacheWrite1h ?? model.pricing.input
        : model.pricing.cacheWrite5m ?? model.pricing.input;
  return rate !== undefined && rate > 0 ? rate : undefined;
}

function weightedCostBucket(a: CostBucket, aWeight: number, b: CostBucket, bWeight: number): CostBucket {
  return {
    uncachedInputTokens: a.uncachedInputTokens * aWeight + b.uncachedInputTokens * bWeight,
    cachedInputTokens: a.cachedInputTokens * aWeight + b.cachedInputTokens * bWeight,
    cacheWriteTokens: a.cacheWriteTokens * aWeight + b.cacheWriteTokens * bWeight,
    outputTokens: a.outputTokens * aWeight + b.outputTokens * bWeight,
    inputCost: a.inputCost * aWeight + b.inputCost * bWeight,
    cacheReadCost: a.cacheReadCost * aWeight + b.cacheReadCost * bWeight,
    cacheWriteCost: a.cacheWriteCost * aWeight + b.cacheWriteCost * bWeight,
    outputCost: a.outputCost * aWeight + b.outputCost * bWeight,
    totalCost: a.totalCost * aWeight + b.totalCost * bWeight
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

function warningsFor(input: ScenarioInput, currentModel: ModelPreset, candidateModel: ModelPreset): string[] {
  const warnings: string[] = [];
  if (currentModel.provider !== candidateModel.provider) {
    warnings.push("Cross-provider switching is modeled as cold unless directly measured elsewhere.");
  }
  if (currentModel.id !== candidateModel.id) {
    warnings.push("Cross-model cache portability is not documented. Candidate warm curves assume future warming only.");
  }
  if (currentModel.provider === "openai" || candidateModel.provider === "openai") {
    warnings.push("OpenAI estimates assume prompt_cache_key is set correctly; cache reads remain best-effort and count toward TPM rate limits.");
  }
  if (currentModel.provider === "fireworks" || candidateModel.provider === "fireworks") {
    warnings.push("Fireworks uses Standard serverless cached-input pricing. Hits depend on stable cache affinity and replica-local cache state; no write fee, minimum, or rounding rule is documented.");
  }
  if (input.chartBasis === "turns") {
    appendCacheMinimumWarning(warnings, currentModel, input.branchPrefixTokens);
    appendCacheMinimumWarning(warnings, candidateModel, input.branchPrefixTokens);
  }
  if (input.chartBasis === "tokens") {
    appendTokenAxisMinimumWarning(warnings, currentModel, input.tokenAxisMax);
    appendTokenAxisMinimumWarning(warnings, candidateModel, input.tokenAxisMax);
  }
  return warnings;
}

function appendCacheMinimumWarning(warnings: string[], model: ModelPreset, tokens: number): void {
  const min = providerMinCacheTokens(model);
  if (min <= 0 || tokens >= min) return;
  appendUniqueWarning(warnings, `Branch prefix is below ${model.label}'s ${formatTokens(min)} cache minimum.`);
}

function appendTokenAxisMinimumWarning(warnings: string[], model: ModelPreset, tokens: number): void {
  const min = providerMinCacheTokens(model);
  if (min <= 0 || tokens >= min) return;
  appendUniqueWarning(warnings, `Token-axis maximum is below ${model.label}'s ${formatTokens(min)} cache minimum.`);
}

function appendUniqueWarning(warnings: string[], warning: string): void {
  if (!warnings.includes(warning)) warnings.push(warning);
}

function addBuckets(totals: Pick<CurvePoint, CurveSeriesKey>, buckets: PointBuckets): Pick<CurvePoint, CurveSeriesKey> {
  return {
    stayCumulative: totals.stayCumulative + buckets.stay.totalCost,
    switchColdCumulative: totals.switchColdCumulative + buckets.switchCold.totalCost,
    switchWarmCumulative: totals.switchWarmCumulative + buckets.switchWarm.totalCost,
    noCacheCumulative: totals.noCacheCumulative + buckets.noCache.totalCost
  };
}

function addPointBuckets(totals: PointBuckets, buckets: PointBuckets): PointBuckets {
  return {
    stay: addCostBucket(totals.stay, buckets.stay),
    switchCold: addCostBucket(totals.switchCold, buckets.switchCold),
    switchWarm: addCostBucket(totals.switchWarm, buckets.switchWarm),
    noCache: addCostBucket(totals.noCache, buckets.noCache)
  };
}

function addCostBucket(a: CostBucket, b: CostBucket): CostBucket {
  return {
    uncachedInputTokens: a.uncachedInputTokens + b.uncachedInputTokens,
    cachedInputTokens: a.cachedInputTokens + b.cachedInputTokens,
    cacheWriteTokens: a.cacheWriteTokens + b.cacheWriteTokens,
    outputTokens: a.outputTokens + b.outputTokens,
    inputCost: a.inputCost + b.inputCost,
    cacheReadCost: a.cacheReadCost + b.cacheReadCost,
    cacheWriteCost: a.cacheWriteCost + b.cacheWriteCost,
    outputCost: a.outputCost + b.outputCost,
    totalCost: a.totalCost + b.totalCost
  };
}

function marginalsFromBuckets(buckets: PointBuckets): Pick<
  CurvePoint,
  "stayMarginal" | "switchColdMarginal" | "switchWarmMarginal" | "noCacheMarginal"
> {
  return {
    stayMarginal: buckets.stay.totalCost,
    switchColdMarginal: buckets.switchCold.totalCost,
    switchWarmMarginal: buckets.switchWarm.totalCost,
    noCacheMarginal: buckets.noCache.totalCost
  };
}

type CurveSeriesKey =
  | "stayCumulative"
  | "switchColdCumulative"
  | "switchWarmCumulative"
  | "noCacheCumulative";

function emptyTotals(): Pick<CurvePoint, CurveSeriesKey> {
  return {
    stayCumulative: 0,
    switchColdCumulative: 0,
    switchWarmCumulative: 0,
    noCacheCumulative: 0
  };
}

function emptyPointBuckets(): PointBuckets {
  return {
    stay: emptyBucket(),
    switchCold: emptyBucket(),
    switchWarm: emptyBucket(),
    noCache: emptyBucket()
  };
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

function formatBreakEvenLabel(chartBasis: ScenarioInput["chartBasis"], point: CurvePoint): string {
  return chartBasis === "turns" ? String(point.turn) : formatTokens(point.tokenCount);
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, Number.isFinite(value) ? value : min));
}

function clampInt(value: number, min: number, max: number): number {
  return Math.round(clamp(value, min, max));
}
