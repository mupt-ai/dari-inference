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

export type BillingPolicyVersion = "legacy" | "savings_v1";

export const BILLING_ADMISSION_ACTION_BY_CODE = {
  credits_exhausted: "add_credits",
  billing_setup_pending: "retry_later",
  billing_blocked: "contact_support",
  concurrency_limited: "retry_later",
} as const;

export type BillingAdmissionDenialCode =
  keyof typeof BILLING_ADMISSION_ACTION_BY_CODE;
export type BillingAdmissionAction =
  (typeof BILLING_ADMISSION_ACTION_BY_CODE)[BillingAdmissionDenialCode];

export type RoutingAdmissionKind =
  | "routed_inference"
  | "auto_router_selection";

export type RoutingAdmission = {
  requestId: string;
  kind: RoutingAdmissionKind;
};

export type BillingAdmissionStamp = {
  billingPolicyVersion: BillingPolicyVersion;
  // Preserve the control plane's exact representation. Parsing and
  // reserializing in JavaScript would truncate Python's microseconds.
  admittedAt: string;
};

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

export type ProviderAuth = BearerProviderAuth | AwsSigV4ProviderAuth;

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
  max_output_tokens?: number | null;
  supported_thinking_levels?: ReasoningEffort[] | null;
  default_thinking_level?: ReasoningEffort | null;
  average_output_tokens?: Partial<Record<ReasoningEffort, number>> | null;
  cost: RouterModelPrice;
  supports_managed_key?: boolean;
  fast_mode?: boolean;
  fast_mode_cost?: RouterModelPrice | null;
  openrouter_routing?: {
    data_collection: "deny";
    zdr: true;
  };
};

export type ResolvedRouter = {
  router_id: string;
  organization_id: string;
  api_key_id: string | null;
  attributed_user_id: string | null;
  enabled_models: string[];
  provider_keys: Partial<Record<Provider, string>>;
  provider_auth?: Partial<Record<Provider, AwsSigV4ProviderAuth>>;
  provider_key_sources?: Partial<Record<Provider, ProviderKeySource>>;
  zdr?: boolean;
  speculative_routing?: boolean;
  primary_retries?: number;
  model_fallback_enabled?: boolean;
  fallback_requires_different_provider?: boolean;
  evals?: RouterEval[];
  // When true, the selector prompt fills missing per-level eval scores by
  // linear interpolation between bracketing known levels.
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
  public_eval_catalog?: PublicEvalCatalogCard[] | null;
  prefix_hits?: RouterPrefixHit[];
  routing_strategy?: RoutingStrategy;
  custom_config?: CustomRouterConfig | null;
  model_thinking_levels?: Record<string, ReasoningEffort[]>;
  fast_models?: string[];
  model_prices?: Record<string, RouterModelPrice>;
  model_configs?: Record<string, ResolvedRouterModelConfig>;
  // Managed-serving exhaustion: set only when the router has a Dari-managed provider key.
  credit_exhausted?: boolean;
  // Org-level exhaustion regardless of key sources; gates spend that always bills org credits.
  org_credits_exhausted?: boolean;
  // Present as a pair only for an admitting resolve. Read-only config/model
  // resolves deliberately omit both fields.
  billing_policy_version?: BillingPolicyVersion | null;
  admitted_at?: string | null;
};
