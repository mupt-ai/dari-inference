import type { RoutingActivityQueryFilters } from "./routingActivity";
import { routingActivityParams } from "./routingActivityParams";
import {
  activitySourceScopeParam,
  type RoutingActivitySourceProtocol,
} from "./routingActivitySources";

export type RoutingConversationSortColumn =
  | "last_active"
  | "messages"
  | "model_steps"
  | "model_switches"
  | "spend"
  | "tokens";

export type RoutingConversationSort = {
  column: RoutingConversationSortColumn;
  direction: "asc" | "desc";
};

export type RoutingConversationParamsFilters = RoutingActivityQueryFilters & {
  sourceProtocols: RoutingActivitySourceProtocol[];
  search?: string;
  sort: RoutingConversationSort;
  limit?: number;
  offset?: number;
};

export function routingConversationParams(
  filters: RoutingConversationParamsFilters,
): URLSearchParams {
  const params = routingActivityParams(filters);
  params.set("source_scope", activitySourceScopeParam(filters.sourceProtocols));
  if (filters.search) params.set("search", filters.search);
  params.set("sort_by", filters.sort.column);
  params.set("sort_direction", filters.sort.direction);
  params.set("limit", String(filters.limit ?? 20));
  params.set("offset", String(filters.offset ?? 0));
  return params;
}
