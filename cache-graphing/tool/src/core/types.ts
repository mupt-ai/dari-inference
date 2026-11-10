export type Provider = "openai" | "anthropic" | "fireworks" | "meta";

export type CachePolicy = "openai-auto" | "anthropic-5m" | "anthropic-1h" | "fireworks-auto" | "meta-unknown";

export type ChartBasis = "turns" | "tokens";

export type ThinkingLevel = "off" | "minimal" | "low" | "medium" | "high" | "xhigh" | "max";

export type ModelPricing = {
  input: number;
  cachedInput: number;
  output: number;
  cacheWrite?: number;
  cacheWrite5m?: number;
  cacheWrite1h?: number;
};

export type ModelPreset = {
  id: string;
  label: string;
  provider: Provider;
  deprecated?: boolean;
  policy: CachePolicy;
  pricing: ModelPricing;
  supportsFastMode: boolean;
  fastModePricing?: ModelPricing;
  supportedThinkingLevels: ThinkingLevel[];
  defaultThinkingLevel: ThinkingLevel;
  averageOutputTokens: Partial<Record<ThinkingLevel, number>>;
  minCacheTokens?: number;
  contextWindow: number;
  sourceNote: string;
};

export type TokenShape = {
  newInputTokensPerTurn: number;
  billedOutputTokensPerTurn: number;
  serializedAssistantTokensPerTurn: number;
};

export type ScenarioInput = {
  currentModelId: string;
  candidateModelId: string;
  branchPrefixTokens: number;
  currentShape: TokenShape;
  candidateShape: TokenShape;
  turns: number;
  tokenAxisMax: number;
  chartBasis: ChartBasis;
  currentHitRate: number;
  candidateHitRate: number;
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
  x: number;
  turn: number;
  tokenCount: number;
  currentInputTokens: number;
  candidateInputTokens: number;
  currentCachedTokens: number;
  candidateCachedTokens: number;
  stayMarginal: number;
  switchColdMarginal: number;
  switchWarmMarginal: number;
  noCacheMarginal: number;
  stayCumulative: number;
  switchColdCumulative: number;
  switchWarmCumulative: number;
  noCacheCumulative: number;
};

export type CurveSeriesKey =
  | "stayCumulative"
  | "switchColdCumulative"
  | "switchWarmCumulative"
  | "noCacheCumulative";

export type TokenWinRange = {
  start: number;
  end: number;
};

export type CurveResult = {
  points: CurvePoint[];
  chartBasis: ChartBasis;
  xAxisLabel: string;
  xValueLabel: string;
  yAxisLabel: string;
  breakEvenX: number | null;
  breakEvenTurn: number | null;
  breakEvenLabel: string | null;
  tokenWinRanges: TokenWinRange[];
  tokenWinLabel: string | null;
  tokenWinAll: boolean;
  currentModel: ModelPreset;
  candidateModel: ModelPreset;
  firstTurn: {
    stay: CostBucket;
    switchCold: CostBucket;
    switchWarm: CostBucket;
    noCache: CostBucket;
  };
  warnings: string[];
};
