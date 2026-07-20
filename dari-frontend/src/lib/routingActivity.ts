import { apiFetch } from "@/lib/api";

export type RoutingActivityStatus =
  | "completed"
  | "provider_error"
  | "selector_error"
  | "aborted";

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
};

export type RoutingActivitySeriesPoint = {
  bucket_start: string;
  model: string;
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
    provider: string | null;
    model_steps: number;
  }>;
  top_api_keys: Array<{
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
  filter_options: {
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
};

export type RoutingActivityOverviewFilters = {
  start: Date;
  end: Date;
  bucketSeconds: number;
  routerId?: string;
  apiKeyIds?: string[];
  userIds?: string[];
  models?: string[];
  provider?: string;
  status?: RoutingActivityStatus;
};

export function getRoutingActivityOverview(
  organizationId: string,
  filters: RoutingActivityOverviewFilters,
  signal?: AbortSignal
): Promise<RoutingActivityOverview> {
  const params = new URLSearchParams({
    from: filters.start.toISOString(),
    to: filters.end.toISOString(),
    bucket_seconds: String(filters.bucketSeconds),
  });
  if (filters.routerId) params.set("router_id", filters.routerId);
  for (const apiKeyId of filters.apiKeyIds ?? []) {
    params.append("api_key_id", apiKeyId);
  }
  for (const userId of filters.userIds ?? []) {
    params.append("user_id", userId);
  }
  for (const model of filters.models ?? []) params.append("model", model);
  if (filters.provider) params.set("provider", filters.provider);
  if (filters.status) params.set("status", filters.status);

  return apiFetch<RoutingActivityOverview>(
    `/v1/organizations/${organizationId}/routing/activity/overview?${params}`,
    { signal }
  );
}
