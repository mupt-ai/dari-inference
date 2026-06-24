export type Provider = "openai" | "anthropic" | "baseten";

export type CachePolicy = "openai-auto" | "anthropic-5m" | "anthropic-1h" | "baseten-auto";

export type ModelPricing = {
  input: number;
  cachedInput: number;
  output: number;
  cacheWrite5m?: number;
  cacheWrite1h?: number;
};

export type ModelPreset = {
  id: string;
  label: string;
  provider: Provider;
  policy: CachePolicy;
  pricing: ModelPricing;
  minCacheTokens?: number;
  contextWindow: number;
  sourceNote: string;
};

export type ScenarioInput = {
  currentModelId: string;
  candidateModelId: string;
  stablePrefixTokens: number;
  newInputTokensPerTurn: number;
  outputTokensPerTurn: number;
  assistantTokensPerTurn: number;
  turns: number;
  currentHitRate: number;
  candidateHitRate: number;
  cacheExpiresAfterTurn: number | null;
  anthropicWriteMode: "5m" | "1h";
};

export type ScenarioPricingOverrides = {
  currentPricing?: ModelPricing;
  candidatePricing?: ModelPricing;
};

export type CostBucket = {
  uncachedInputTokens: number;
  cachedInputTokens: number;
  cacheWriteTokens: number;
  outputTokens: number;
  inputCost: number;
  cacheReadCost: number;
  cacheWriteCost: number;
  outputCost: number;
  totalCost: number;
};

export type CurvePoint = {
  turn: number;
  inputTokens: number;
  cachedTokens: number;
  stayMarginal: number;
  switchColdMarginal: number;
  switchWarmMarginal: number;
  noCacheMarginal: number;
  partialHitMarginal: number;
  stayCumulative: number;
  switchColdCumulative: number;
  switchWarmCumulative: number;
  noCacheCumulative: number;
  partialHitCumulative: number;
};

export type CurveSeriesKey =
  | "stayCumulative"
  | "switchColdCumulative"
  | "switchWarmCumulative"
  | "noCacheCumulative"
  | "partialHitCumulative";

export type CurveResult = {
  points: CurvePoint[];
  breakEvenTurn: number | null;
  currentModel: ModelPreset;
  candidateModel: ModelPreset;
  firstTurn: {
    stay: CostBucket;
    switchCold: CostBucket;
    switchWarm: CostBucket;
    noCache: CostBucket;
    partialHit: CostBucket;
  };
  warnings: string[];
};

export type ImportedUsage = {
  model?: string;
  provider?: Provider | "openrouter" | "unknown";
  promptTokens?: number;
  completionTokens?: number;
  cachedTokens?: number;
  cacheReadTokens?: number;
  cacheCreationTokens?: number;
  rawFormat: string;
};
