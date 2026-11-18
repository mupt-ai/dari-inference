import { activityFetch } from "@/lib/api";
import type { ReasoningEffort } from "@/lib/reasoning";
import type {
  RoutingActivityProtocolQueryFilters,
  RoutingActivitySeriesFilters,
} from "@/lib/routingActivity";
import {
  routingActivityPeopleKeysParams,
  routingActivityPeopleSeriesParams,
} from "@/lib/routingPeopleActivityParams";

export {
  routingActivityPeopleKeysParams,
  routingActivityPeopleSeriesParams,
} from "@/lib/routingPeopleActivityParams";

export type RoutingActivityIdentityApiKey = {
  id: string;
  label: string;
  key_prefix: string;
  status: "active" | "expired" | "revoked";
  model_steps: number;
};

export type RoutingActivityIdentityModelMix = {
  model: string;
  thinking_level: ReasoningEffort | null;
  provider: string | null;
  model_steps: number;
};

export type RoutingActivityIdentity = {
  id: string;
  identity_type: "person" | "api_key";
  user_id: string | null;
  api_key_id: string | null;
  name: string;
  email: string | null;
  api_keys: RoutingActivityIdentityApiKey[];
  conversations: number;
  messages_sent: number;
  model_steps: number;
  provider_total_tokens: number;
  provider_cache_read_tokens: number;
  provider_spend_usd: string | null;
  latest_at: string;
  model_mix: RoutingActivityIdentityModelMix[];
};

export type RoutingActivityPersonSeriesPoint = {
  bucket_start: string;
  user_id: string;
  messages_sent: number;
  model_steps: number;
  conversations: number;
  provider_total_tokens: number;
  provider_spend_usd: string | null;
};

export type RoutingActivityActivePeoplePoint = {
  bucket_start: string;
  active_people: number;
};

export type RoutingActivityComparisonUser = {
  id: string;
  name: string;
  email: string;
};

export type RoutingActivityPeopleKeys = {
  from_at: string;
  to_at: string;
  identities: RoutingActivityIdentity[];
  identity_count: number;
  limit: number;
  offset: number;
  next_offset: number | null;
};

export type RoutingActivityPeopleSeries = {
  from_at: string;
  to_at: string;
  bucket_seconds: number;
  active_people_series: RoutingActivityActivePeoplePoint[];
  comparison_users: RoutingActivityComparisonUser[];
  people_series: RoutingActivityPersonSeriesPoint[];
};

export type RoutingActivityIdentityScope = "all" | "people" | "keys";
export type RoutingActivityIdentitySort =
  | "identity"
  | "keys"
  | "conversations"
  | "messages"
  | "tokens"
  | "spend"
  | "last_active";

export type RoutingActivityPeopleKeysFilters = RoutingActivityProtocolQueryFilters & {
  search?: string;
  identityScope?: RoutingActivityIdentityScope;
  sortBy?: RoutingActivityIdentitySort;
  sortDirection?: "asc" | "desc";
  limit?: number;
  offset?: number;
};

export type RoutingActivityPeopleSeriesFilters = RoutingActivitySeriesFilters & {
  comparisonUserIds?: string[];
};

export function getRoutingActivityPeopleKeys(
  organizationId: string,
  filters: RoutingActivityPeopleKeysFilters,
  signal?: AbortSignal,
): Promise<RoutingActivityPeopleKeys> {
  const params = routingActivityPeopleKeysParams(filters);
  return activityFetch<RoutingActivityPeopleKeys>(
    `/v1/organizations/${organizationId}/routing/activity/people-keys?${params}`,
    { signal },
  );
}

export function getRoutingActivityPeopleSeries(
  organizationId: string,
  filters: RoutingActivityPeopleSeriesFilters,
  signal?: AbortSignal,
): Promise<RoutingActivityPeopleSeries> {
  const params = routingActivityPeopleSeriesParams(filters);
  return activityFetch<RoutingActivityPeopleSeries>(
    `/v1/organizations/${organizationId}/routing/activity/people-series?${params}`,
    { signal },
  );
}
