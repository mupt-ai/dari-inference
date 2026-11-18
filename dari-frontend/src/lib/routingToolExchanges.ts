import { activityFetch } from "@/lib/api";
import {
  routingActivityParams,
  type RoutingActivityQueryFilters,
} from "@/lib/routingActivity";
import {
  activitySourceScopeParam,
  type RoutingActivitySourceProtocol,
} from "@/lib/routingActivitySources";

export type RoutingToolExchangeState =
  | "matched"
  | "unmatched_call"
  | "orphan_result";

type RoutingToolExchangeBase = {
  state: RoutingToolExchangeState;
  tool_call_id: string | null;
  source_protocol: RoutingActivitySourceProtocol;
  router_id: string | null;
  api_key_id: string | null;
};

export type RoutingMatchedToolExchange = RoutingToolExchangeBase & {
  state: "matched";
  tool_call_id: string;
  capability_id: string;
  observed_name: string;
  call_event_id: string;
  call_request_id: string;
  call_received_at: string;
  call_completed_at: string;
  result_observation_id: string;
  result_request_id: string;
  result_observed_at: string;
  result_turnaround_ms: number;
};

export type RoutingUnmatchedToolCall = RoutingToolExchangeBase & {
  state: "unmatched_call";
  capability_id: string;
  observed_name: string;
  call_event_id: string;
  call_request_id: string;
  call_received_at: string;
  call_completed_at: string | null;
};

export type RoutingOrphanToolResult = RoutingToolExchangeBase & {
  state: "orphan_result";
  tool_call_id: string;
  result_observation_id: string;
  result_request_id: string;
  result_observed_at: string;
};

export type RoutingToolExchange =
  | RoutingMatchedToolExchange
  | RoutingUnmatchedToolCall
  | RoutingOrphanToolResult;

export type RoutingToolExchangePage = {
  total_items: number | null;
  items: RoutingToolExchange[];
  next_offset: number | null;
};

export type RoutingToolExchangeFilters = RoutingActivityQueryFilters & {
  sourceProtocols: RoutingActivitySourceProtocol[];
  states: RoutingToolExchangeState[];
  capabilityId?: string;
  requestIds?: string[];
  includeTotal?: boolean;
  limit?: number;
  offset?: number;
};

export function getRoutingToolExchanges(
  organizationId: string,
  filters: RoutingToolExchangeFilters,
  signal?: AbortSignal,
): Promise<RoutingToolExchangePage> {
  const params = routingActivityParams(filters);
  params.set("source_scope", activitySourceScopeParam(filters.sourceProtocols));
  for (const state of filters.states) params.append("exchange_state", state);
  if (filters.capabilityId) params.set("capability_id", filters.capabilityId);
  for (const requestId of filters.requestIds ?? []) {
    params.append("request_id", requestId);
  }
  params.set("include_total", String(filters.includeTotal ?? false));
  params.set("limit", String(filters.limit ?? 20));
  params.set("offset", String(filters.offset ?? 0));
  return activityFetch<RoutingToolExchangePage>(
    `/v1/organizations/${encodeURIComponent(organizationId)}/routing/activity/tool-exchanges?${params}`,
    { signal },
  );
}
