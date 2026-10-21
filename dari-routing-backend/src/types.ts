import type {
  CustomRouterConfig,
  Provider,
  ReasoningEffort,
  RouterEval,
  RouterEvalScore,
  RouterModelPrice,
  RouterPrefixHit,
  RoutingStrategy,
} from "@mupt-ai/dari-router/policy-engine";
// Control-plane contract types private to the hosted routing runtime. All
// algorithmic routing types live in @mupt-ai/dari-router.

// "subscription" is a personal Codex/Claude Code plan serving the request in
// place of the router's configured key. It bills no tokens, so it never takes
// the managed-key billing path, and telemetry reports it as its own source.
export type ProviderKeySource = "user" | "managed" | "subscription";

export type BearerProviderAuth = {
  type: "bearer";
  apiKey: string;
};

export type AwsSigV4ProviderAuth = {
  type: "aws_sigv4";
  access_key_id: string;
  secret_access_key: string;
  session_token?: string | null;
  region: string;
};

// A customer IAM role the routing runtime assumes with Dari's own AWS
// identity before signing Bedrock requests; the resolve payload carries no
// customer secret for this type.
export type AwsAssumeRoleProviderAuth = {
  type: "aws_assume_role";
  role_arn: string;
  external_id: string;
  region: string;
};

// Authentication a provider call can use directly.
export type ResolvedProviderAuth = BearerProviderAuth | AwsSigV4ProviderAuth;

export type ProviderAuth = ResolvedProviderAuth | AwsAssumeRoleProviderAuth;

export type AwsProviderAuth = AwsSigV4ProviderAuth | AwsAssumeRoleProviderAuth;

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

export type ClientHarness = "claude_code";

export type ResolvedRouterModelConfig = {
  provider: string;
  native_model_id: string;
  api: string;
  base_url?: string | null;
  context_window?: number | null;
  standard_context_limit?: number | null;
  allow_long_context?: boolean;
  max_output_tokens?: number | null;
  supported_thinking_levels?: ReasoningEffort[] | null;
  default_thinking_level?: ReasoningEffort | null;
  average_output_tokens?: Partial<Record<ReasoningEffort, number>> | null;
  cost: RouterModelPrice;
  supports_managed_key?: boolean;
  fast_mode?: boolean;
  fast_mode_cost?: RouterModelPrice | null;
  // Copied from the router at execution time, like allow_long_context.
  zdr?: boolean;
};

export type ResolvedRouter = {
  router_id: string;
  organization_id: string;
  api_key_id: string | null;
  attributed_user_id: string | null;
  enabled_models: string[];
  provider_keys: Partial<Record<Provider, string>>;
  provider_auth?: Partial<Record<Provider, AwsProviderAuth>>;
  provider_key_sources?: Partial<Record<Provider, ProviderKeySource>>;
  // Execution provider -> the user's subscription credential serving it.
  subscription_credential_ids?: Partial<Record<Provider, string>>;
  zdr?: boolean;
  allow_long_context?: boolean;
  speculative_routing?: boolean;
  primary_retries?: number;
  model_fallback_enabled?: boolean;
  fallback_requires_different_provider?: boolean;
  evals?: RouterEval[];
  // When true, fill missing eval scores using thinking-level ratios or an
  // explicitly mapped predecessor model.
  eval_score_imputation?: boolean;
  // Absent means ON: image-bearing requests exclude candidates whose model
  // cannot accept image input before strategy resolution.
  image_capability_filtering?: boolean;
  // Absent means ON — deliberate: training-side frozen resolves predate the
  // key and must keep lease-context behavior. The control plane always sends
  // an explicit value for managed routers (default false). When off, selector
  // inputs carry no task or lease_history keys and no lease history is
  // reconstructed, matching the pre-lease-context wire shape exactly.
  lease_context_enabled?: boolean;
  // Absent means OFF: the selector sees `<image omitted>` placeholders. When
  // true, request images are numbered in the selector prompt and attached to
  // the policy call as image parts, provided the deployed policy accepts them.
  selector_image_input_enabled?: boolean;
  public_eval_catalog?: PublicEvalCatalogCard[] | null;
  prefix_hits?: RouterPrefixHit[];
  routing_strategy?: RoutingStrategy;
  custom_config?: CustomRouterConfig | null;
  model_thinking_levels?: Record<string, ReasoningEffort[]>;
  fast_models?: string[];
  model_prices?: Record<string, RouterModelPrice>;
  model_configs?: Record<string, ResolvedRouterModelConfig>;
  // The organization's credits are exhausted: only models a personal
  // subscription serves keep serving; every other billable request is refused.
  credit_exhausted?: boolean;
  // False when the organization is not on the Autorouting plan. A missing
  // value is treated as enabled so mixed control-plane deploys keep routing.
  autorouting_enabled?: boolean;
};
