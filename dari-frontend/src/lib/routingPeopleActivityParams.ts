import { routingActivityParams } from "./routingActivityParams";
import { activitySourceScopeParam } from "./routingActivitySources";
import type {
  RoutingActivityPeopleKeysFilters,
  RoutingActivityPeopleSeriesFilters,
} from "./routingPeopleActivity";

export function routingActivityPeopleKeysParams(
  filters: RoutingActivityPeopleKeysFilters,
): URLSearchParams {
  const params = routingActivityParams(filters);
  params.set("source_scope", activitySourceScopeParam(filters.sourceProtocols));
  if (filters.search) params.set("search", filters.search);
  if (filters.identityScope && filters.identityScope !== "all") {
    params.set("identity_scope", filters.identityScope);
  }
  if (filters.sortBy && filters.sortBy !== "last_active") {
    params.set("sort_by", filters.sortBy);
  }
  if (filters.sortDirection && filters.sortDirection !== "desc") {
    params.set("sort_direction", filters.sortDirection);
  }
  if (filters.limit !== undefined) params.set("limit", String(filters.limit));
  if (filters.offset !== undefined) params.set("offset", String(filters.offset));
  return params;
}

export function routingActivityPeopleSeriesParams(
  filters: RoutingActivityPeopleSeriesFilters,
): URLSearchParams {
  const params = routingActivityParams(filters);
  params.set("bucket_seconds", String(filters.bucketSeconds));
  params.set("source_scope", activitySourceScopeParam(filters.sourceProtocols));
  for (const userId of filters.comparisonUserIds ?? []) {
    params.append("comparison_user_id", userId);
  }
  return params;
}
