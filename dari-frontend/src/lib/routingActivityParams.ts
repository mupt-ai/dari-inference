import type { RoutingActivityQueryFilters } from "./routingActivity";

export function routingActivityParams(
  filters: RoutingActivityQueryFilters,
): URLSearchParams {
  const params = new URLSearchParams({
    from: filters.start.toISOString(),
    to: filters.end.toISOString(),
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
  return params;
}
