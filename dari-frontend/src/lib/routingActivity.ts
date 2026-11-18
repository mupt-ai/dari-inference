import { activityFetch } from "@/lib/api";
import type { ReasoningEffort } from "@/lib/reasoning";
import type { ResolvedProviderKeySource } from "@/lib/auth";
import { routingActivityParams } from "@/lib/routingActivityParams";
import {
  activitySourceScopeParam,
  type RoutingActivitySourceProtocol,
} from "@/lib/routingActivitySources";

export { routingActivityParams } from "@/lib/routingActivityParams";

export type RoutingActivityStatus =
  "completed" | "provider_error" | "selector_error" | "aborted";

export type RoutingActivitySummary = {
  messages_sent: number;
  model_steps: number;
  provider_input_tokens: number;
  provider_cache_read_tokens: number;
  provider_cache_write_tokens: number;
  provider_output_tokens: number;
  provider_total_tokens: number;
  provider_spend_usd: string | null;
  priced_model_steps: number;
  unpriced_model_steps: number;
  predicted_warm_requests: number;
  predicted_warm_without_cache_read: number;
  savings_vs_most_expensive_usd: string | null;
};

export type RoutingActivitySeriesPoint = {
  bucket_start: string;
  model: string;
  thinking_level: ReasoningEffort | null;
  provider: string | null;
  messages_sent: number;
  model_steps: number;
  provider_input_tokens: number;
  provider_cache_read_tokens: number;
  provider_cache_write_tokens: number;
  provider_output_tokens: number;
  provider_total_tokens: number;
  provider_spend_usd: string | null;
  priced_model_steps: number;
  unpriced_model_steps: number;
};

export type RoutingActivityOverview = {
  from_at: string;
  to_at: string;
  bucket_seconds: number;
  summary: RoutingActivitySummary;
  series: RoutingActivitySeriesPoint[];
  model_mix: Array<{
    model: string;
    thinking_level: ReasoningEffort | null;
    provider: string | null;
    model_steps: number;
  }>;
  api_keys: Array<{
    api_key_id: string | null;
    label: string;
    key_prefix: string | null;
    assigned_user_id: string | null;
    assigned_user_name: string | null;
    messages_sent: number;
    model_steps: number;
    provider_total_tokens: number;
    provider_spend_usd: string | null;
    priced_model_steps: number;
    unpriced_model_steps: number;
    latest_at: string;
  }>;
  key_sources: RoutingActivityKeySource[];
};

export type RoutingActivityKeySource = {
  key_source: ResolvedProviderKeySource | null;
  model_steps: number;
  provider_input_tokens: number;
  provider_cache_read_tokens: number;
  provider_cache_write_tokens: number;
  provider_output_tokens: number;
  provider_total_tokens: number;
  provider_spend_usd: string | null;
  priced_model_steps: number;
  unpriced_model_steps: number;
};

export type RoutingActivitySeries = {
  from_at: string;
  to_at: string;
  bucket_seconds: number;
  summary: RoutingActivitySummary;
  series: RoutingActivitySeriesPoint[];
};

export type RoutingActivityRouterSeriesPoint = {
  bucket_start: string;
  messages_sent: number;
};

export type RoutingActivityRouterSummary = {
  router_id: string;
  messages_sent: number;
  completed_requests: number;
  provider_error_requests: number;
  selector_error_requests: number;
  aborted_requests: number;
  provider_spend_usd: string | null;
  savings_vs_most_expensive_usd: string | null;
  series: RoutingActivityRouterSeriesPoint[];
};

export type RoutingActivityRouters = {
  from_at: string;
  to_at: string;
  bucket_seconds: number;
  routers: RoutingActivityRouterSummary[];
};

export type RoutingActivityFilterOptions = {
  routers: Array<{ id: string; name: string }>;
  api_keys: Array<{
    id: string;
    label: string;
    key_prefix: string;
    assigned_user_id: string | null;
    assigned_user_name: string | null;
  }>;
  users: Array<{ id: string; name: string; email: string }>;
  models: Array<{ id: string; providers: string[] }>;
  providers: string[];
};

export type RoutingActivityQueryFilters = {
  start: Date;
  end: Date;
  routerId?: string;
  apiKeyIds?: string[];
  userIds?: string[];
  models?: string[];
  provider?: string;
  status?: RoutingActivityStatus;
};

export type RoutingActivityProtocolQueryFilters = RoutingActivityQueryFilters & {
  sourceProtocols: RoutingActivitySourceProtocol[];
};

export type RoutingActivitySeriesFilters = RoutingActivityProtocolQueryFilters & {
  bucketSeconds: number;
};

export type RoutingActivityOverviewFilters = RoutingActivitySeriesFilters;

export type RoutingActivityModel = {
  model: string;
  thinking_level: ReasoningEffort | null;
  provider: string | null;
  model_steps: number;
  provider_input_tokens: number;
  provider_cache_read_tokens: number;
  provider_cache_write_tokens: number;
  provider_output_tokens: number;
  provider_total_tokens: number;
  provider_spend_usd: string | null;
  provider_cost_per_step_usd: string | null;
  priced_model_steps: number;
  unpriced_model_steps: number;
  provider_latency_p95_ms: number | null;
  non_completed_steps: number;
  non_completion_rate: number;
  savings_vs_most_expensive_usd: string | null;
};

export type RoutingActivityModelTransition = {
  from_model: string;
  from_thinking_level: ReasoningEffort | null;
  from_provider: string;
  to_model: string;
  to_thinking_level: ReasoningEffort | null;
  to_provider: string;
  occurrences: number;
  conversations: number;
  tool_continuations: number;
  switch_share: number;
};

export type RoutingActivityModels = {
  from_at: string;
  to_at: string;
  summary: {
    model_steps: number;
    observed_conversations: number;
    switched_conversations: number;
    switched_conversation_rate: number;
    model_switches: number;
    thinking_level_switches: number;
    cross_provider_switches: number;
    cross_provider_switch_rate: number;
  };
  models: RoutingActivityModel[];
  transitions: RoutingActivityModelTransition[];
  transitions_truncated: boolean;
};

export function getRoutingActivityFilterOptions(
  organizationId: string,
  filters: Pick<RoutingActivityQueryFilters, "start" | "end"> & {
    sourceProtocols: RoutingActivitySourceProtocol[];
  },
  signal?: AbortSignal,
): Promise<RoutingActivityFilterOptions> {
  const params = routingActivityParams(filters);
  params.set("source_scope", activitySourceScopeParam(filters.sourceProtocols));
  return activityFetch<RoutingActivityFilterOptions>(
    `/v1/organizations/${organizationId}/routing/activity/filter-options?${params}`,
    { signal },
  );
}

export function getRoutingActivitySeries(
  organizationId: string,
  filters: RoutingActivitySeriesFilters,
  signal?: AbortSignal,
): Promise<RoutingActivitySeries> {
  const params = routingActivityParams(filters);
  params.set("bucket_seconds", String(filters.bucketSeconds));
  params.set("source_scope", activitySourceScopeParam(filters.sourceProtocols));
  return activityFetch<RoutingActivitySeries>(
    `/v1/organizations/${organizationId}/routing/activity/series?${params}`,
    { signal },
  );
}

export function getRoutingActivityRouters(
  organizationId: string,
  filters: RoutingActivitySeriesFilters,
  signal?: AbortSignal,
): Promise<RoutingActivityRouters> {
  const params = routingActivityParams(filters);
  params.set("bucket_seconds", String(filters.bucketSeconds));
  params.set("source_scope", activitySourceScopeParam(filters.sourceProtocols));
  return activityFetch<RoutingActivityRouters>(
    `/v1/organizations/${organizationId}/routing/activity/routers?${params}`,
    { signal },
  );
}

export function getRoutingActivityOverview(
  organizationId: string,
  filters: RoutingActivityOverviewFilters,
  signal?: AbortSignal,
): Promise<RoutingActivityOverview> {
  const params = routingActivityParams(filters);
  params.set("bucket_seconds", String(filters.bucketSeconds));
  params.set("source_scope", activitySourceScopeParam(filters.sourceProtocols));

  return activityFetch<RoutingActivityOverview>(
    `/v1/organizations/${organizationId}/routing/activity/overview?${params}`,
    { signal },
  );
}

export function getRoutingActivityModels(
  organizationId: string,
  filters: RoutingActivityProtocolQueryFilters,
  signal?: AbortSignal,
): Promise<RoutingActivityModels> {
  const params = routingActivityParams(filters);
  params.set("source_scope", activitySourceScopeParam(filters.sourceProtocols));
  return activityFetch<RoutingActivityModels>(
    `/v1/organizations/${organizationId}/routing/activity/models?${params}`,
    { signal },
  );
}
