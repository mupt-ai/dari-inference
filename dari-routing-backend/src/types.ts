export type Provider = "openai" | "anthropic" | "openrouter";
export type ProviderKeySource = "user" | "managed";

export type ChatMessage = {
  role: string;
  content?: string | Array<Record<string, unknown>> | null;
  tool_call_id?: string;
  tool_calls?: Array<Record<string, unknown>>;
};

export type RoutingOptions = {
  instructions?: string;
};

export type ReasoningEffort = "off" | "minimal" | "low" | "medium" | "high" | "xhigh";

export type ReasoningOptions = {
  effort?: ReasoningEffort;
};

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
  temperature?: number;
  top_p?: number;
  max_tokens?: number;
  max_completion_tokens?: number;
  stop?: string | string[];
  tools?: Array<Record<string, unknown>>;
  tool_choice?: string | Record<string, unknown>;
  response_format?: ResponseFormat;
  reasoning_effort?: ReasoningEffort;
  reasoning?: ReasoningOptions;
  metadata?: Record<string, unknown>;
  user?: string;
  routing?: RoutingOptions;
};

export type RoutingDecision = {
  selectedModel: string;
  reason: string;
};

export type RouterEvalScore = {
  model_id: string;
  score: number;
  notes?: string | null;
};

export type RouterEval = {
  id: string;
  name: string;
  description?: string | null;
  min_score: number;
  max_score: number;
  source_kind: "dari_curated" | "user_upload";
  scores: RouterEvalScore[];
};

export type RoutingStrategy = "slm" | "heuristic";

export type HeuristicRouterConfig = {
  performance_weight: number;
  price_weight: number;
  eval_weights?: Record<string, number>;
};

export type RouterModelPrice = {
  input: number;
  output: number;
};

export type ResolvedRouter = {
  organization_id: string;
  enabled_models: string[];
  provider_keys: Partial<Record<Provider, string>>;
  provider_key_sources?: Partial<Record<Provider, ProviderKeySource>>;
  evals?: RouterEval[];
  routing_strategy?: RoutingStrategy;
  heuristic_config?: HeuristicRouterConfig | null;
  model_prices?: Record<string, RouterModelPrice>;
};
