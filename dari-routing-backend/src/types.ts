export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export type Provider = string;
export type ProviderKeySource = "user" | "managed";

export type ChatMessage = {
  role: string;
  content?: string | Array<Record<string, unknown>> | null;
  tool_call_id?: string;
  tool_calls?: Array<Record<string, unknown>>;
};

export const REASONING_EFFORTS = ["off", "minimal", "low", "medium", "high", "xhigh", "max"] as const;
export type ReasoningEffort = (typeof REASONING_EFFORTS)[number];

export function isReasoningEffort(value: unknown): value is ReasoningEffort {
  return typeof value === "string" && REASONING_EFFORTS.some((effort) => effort === value);
}

export type ResponseFormat =
  | { type: "text" }
  | { type: "json_object" }
  | {
      type: "json_schema";
      json_schema: {
        name: string;
        schema: Record<string, unknown>;
        strict?: boolean;
        description?: string;
      };
    };

export type ChatCompletionRequest = {
  model?: string;
  messages?: ChatMessage[];
  stream?: boolean;
  source_protocol?: "openai_chat" | "openai_responses";
  prompt_cache_key?: string;
  temperature?: number;
  top_p?: number;
  max_tokens?: number;
  max_completion_tokens?: number;
  stop?: string | string[];
  tools?: Array<Record<string, unknown>>;
  tool_choice?: string | Record<string, unknown>;
  parallel_tool_calls?: boolean;
  response_format?: ResponseFormat;
  reasoning_effort?: ReasoningEffort;
  metadata?: Record<string, unknown>;
  user?: string;
};

export type RoutingCandidate = {
  model: string;
  reasoningEffort: ReasoningEffort;
};

export function routingCandidateKey(candidate: RoutingCandidate): string {
  return `${candidate.model}\u0000${candidate.reasoningEffort}`;
}

export function sameRoutingCandidate(
  left: RoutingCandidate,
  right: RoutingCandidate,
): boolean {
  return left.model === right.model && left.reasoningEffort === right.reasoningEffort;
}

export type RoutingDecision = {
  selectedModel: string;
  reasoningEffort: ReasoningEffort;
  reason: string;
};

export type RouterEvalScore = {
  model_id: string;
  score: number;
  notes?: string | null;
  thinking_level?: ReasoningEffort | null;
};

export type RouterEval = {
  id: string;
  name: string;
  description?: string | null;
  min_score: number;
  max_score: number;
  scores: RouterEvalScore[];
};

export type PublicEvalCatalogScore = RouterEvalScore & {
  source_row_name?: string | null;
  source_date?: string | null;
  last_synced_at?: string | null;
  sample_count?: number | null;
};

export type PublicEvalCatalogCard = Omit<RouterEval, "scores"> & {
  source_id: string;
  source_name: string;
  source_url: string;
  harness: string;
  updated_at: string | null;
  scores: PublicEvalCatalogScore[];
};

export type ResolvedRouterPrefixHit = {
  hash: string;
  conversation_id: string;
  model: string;
  // Selector recommendation to use for the next turn. The serving model
  // remains separate because it owns this prefix's provider-cache metadata.
  next_model?: string | null;
  next_reasoning_effort?: ReasoningEffort | null;
  message_depth: number;
  block_depth: number;
  prompt_tokens: number;
  input_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  tool_choice_fp: string;
  response_format_fp: string;
  // Effective reasoning bucket the serving request ran with ("off" groups
  // omitted/off payloads). Null on entries written before buckets existed.
  reasoning_bucket?: string | null;
  reason: string | null;
  updated_at: string;
};

export type RoutingStrategy = "slm" | "heuristic" | "custom";

export type HeuristicRouterConfig = {
  performance_weight: number;
  price_weight: number;
  eval_weights?: Record<string, number>;
};

export type CustomRouterRule = {
  // Natural-language condition describing when this rule applies, e.g.
  // "planning and architecture" or "implementation".
  when: string;
  // The enabled model serving matching requests. Null means the router
  // chooses among that model's enabled thinking levels automatically.
  use: string;
  thinking_level?: ReasoningEffort | null;
};

export type CustomRouterConfig = {
  rules: CustomRouterRule[];
  default?: string | null;
  default_thinking_level?: ReasoningEffort | null;
};

export type RouterModelPrice = {
  input: number;
  output: number;
  cached_input?: number | null;
  cache_write?: number | null;
};

export type ResolvedRouterModelConfig = {
  provider: string;
  native_model_id: string;
  api: string;
  base_url?: string | null;
  context_window?: number | null;
  supported_thinking_levels?: ReasoningEffort[] | null;
  default_thinking_level?: ReasoningEffort | null;
  average_output_tokens?: Partial<Record<ReasoningEffort, number>> | null;
  cost: RouterModelPrice;
  supports_managed_key?: boolean;
  fast_mode?: boolean;
  fast_mode_cost?: RouterModelPrice | null;
};

export type ResolvedRouter = {
  organization_id: string;
  api_key_id: string | null;
  attributed_user_id: string | null;
  enabled_models: string[];
  provider_keys: Partial<Record<Provider, string>>;
  provider_key_sources?: Partial<Record<Provider, ProviderKeySource>>;
  zdr?: boolean;
  speculative_routing?: boolean;
  primary_retries?: number;
  model_fallback_enabled?: boolean;
  fallback_requires_different_provider?: boolean;
  evals?: RouterEval[];
  public_eval_catalog?: PublicEvalCatalogCard[] | null;
  prefix_hits?: ResolvedRouterPrefixHit[];
  routing_strategy?: RoutingStrategy;
  heuristic_config?: HeuristicRouterConfig | null;
  custom_config?: CustomRouterConfig | null;
  model_thinking_levels?: Record<string, ReasoningEffort[]>;
  fast_models?: string[];
  model_prices?: Record<string, RouterModelPrice>;
  model_configs?: Record<string, ResolvedRouterModelConfig>;
  credit_exhausted?: boolean;
};

export type PrefixHit = {
  entry: ResolvedRouterPrefixHit;
  depth: number;
};

export type ChainHits = {
  deepest?: PrefixHit;
  perModel: Map<string, PrefixHit>;
  // Deepest hit per model per reasoning bucket. Effort-keyed provider caches
  // keep one warm partition per effective effort (partitions coexist:
  // A -> B -> A reuses A's still-warm entry), so warm-prefix selection must
  // not let a deeper cross-bucket entry shadow a valid same-bucket one.
  // Entries written before buckets existed live under null.
  perModelBuckets: Map<string, Map<string | null, PrefixHit>>;
};

export type FixedTurnCostEstimate = {
  projected_turns: number;
  output_tokens_per_turn: number;
  assumed_reasoning_effort: ReasoningEffort;
  total_cost_usd: number;
};

export type CandidateCostEstimate = {
  model: string;
  reasoning_effort: ReasoningEffort;
  warm_tokens: number;
  est_prompt_tokens: number;
  est_input_cost_usd: number | null;
  output_cost_per_mtok: number | null;
  pricing_known: boolean;
  fixed_turn_cost_estimate: FixedTurnCostEstimate | null;
};

export type PreviousDecision = {
  model: string;
  reasoningEffort: ReasoningEffort;
  reason: string;
};
