import { activityFetch } from "@/lib/api";
import {
  routingActivityParams,
  type RoutingActivityOverviewFilters,
  type RoutingActivityQueryFilters,
} from "@/lib/routingActivity";
import {
  activitySourceScopeParam,
  type RoutingActivitySourceProtocol,
} from "@/lib/routingActivitySources";

export type RoutingToolSkillMode = "tools" | "skills";

export type RoutingToolSkillTopIdentity = {
  id: string;
  identity_type: "person" | "api_key";
  name: string;
  detail: string;
  uses: number;
  file_reads: number;
};

export type RoutingToolSkillItem = {
  capability_id: string;
  observed_name: string;
  uses: number;
  file_reads: number;
  identity_count: number;
  top_identity: RoutingToolSkillTopIdentity | null;
  latest_at: string;
};

export type RoutingToolSkillSeriesPoint = {
  bucket_start: string;
  capability_id: string;
  observed_name: string;
  uses: number;
  file_reads: number;
};

export type RoutingToolSkillAggregateSeriesPoint = {
  bucket_start: string;
  uses: number;
  file_reads: number;
};

export type RoutingToolSkillActivity = {
  from_at: string;
  to_at: string;
  bucket_seconds: number;
  mode: RoutingToolSkillMode;
  total_uses: number;
  total_file_reads: number;
  total_items: number;
  items_truncated: boolean;
  items: RoutingToolSkillItem[];
  series: RoutingToolSkillSeriesPoint[];
  aggregate_series: RoutingToolSkillAggregateSeriesPoint[];
  selected_series_ids: string[];
};

export type RoutingToolSkillInventoryPage = {
  total_items: number;
  items: RoutingToolSkillItem[];
  next_offset: number | null;
};

export type RoutingToolSkillIdentityApiKey = {
  id: string;
  label: string;
  key_prefix: string;
  uses: number;
  file_reads: number;
};

export type RoutingToolSkillIdentity = {
  id: string;
  identity_type: "person" | "api_key";
  name: string;
  detail: string;
  uses: number;
  file_reads: number;
  latest_at: string;
  api_keys: RoutingToolSkillIdentityApiKey[];
};

export type RoutingToolSkillVersion = {
  version: string | null;
  uses: number;
  file_reads: number;
  latest_at: string;
};

export type RoutingToolSkillEvidenceSource =
  | "model_tool_call"
  | "skill_content_injection"
  | "skill_command_expansion"
  | "skill_tool_activation"
  | "skill_file_read";

export type RoutingSkillEvidenceSource = Exclude<
  RoutingToolSkillEvidenceSource,
  "model_tool_call"
>;

export type RoutingToolSkillOrigin = {
  capability_id: string;
  source_protocol: RoutingActivitySourceProtocol;
  evidence_source: RoutingToolSkillEvidenceSource;
  uses: number;
  file_reads: number;
};

export type RoutingToolSkillDetail = {
  from_at: string;
  to_at: string;
  bucket_seconds: number;
  mode: RoutingToolSkillMode;
  item: RoutingToolSkillItem;
  series: RoutingToolSkillSeriesPoint[];
  identities: RoutingToolSkillIdentity[];
  versions: RoutingToolSkillVersion[];
  sources: Array<{
    source: RoutingToolSkillEvidenceSource;
    uses: number;
    file_reads: number;
  }>;
  origins: RoutingToolSkillOrigin[];
};

export type RoutingToolSkillActivityFilters = RoutingActivityOverviewFilters & {
  mode: RoutingToolSkillMode;
  seriesMetric: "uses" | "file_reads" | "activity";
  seriesIds?: string[];
};

export type RoutingToolSkillDetailFilters = RoutingActivityOverviewFilters & {
  mode: RoutingToolSkillMode;
  capabilityId: string;
};

export type RoutingToolSkillInventoryFilters = RoutingActivityQueryFilters & {
  sourceProtocols: RoutingActivitySourceProtocol[];
  mode: RoutingToolSkillMode;
  search: string;
  sortBy: "name" | "uses" | "file_reads" | "latest";
  sortDirection: "asc" | "desc";
  limit: number;
  offset: number;
};

export function getRoutingToolSkillActivity(
  organizationId: string,
  filters: RoutingToolSkillActivityFilters,
  signal?: AbortSignal
): Promise<RoutingToolSkillActivity> {
  const params = routingToolSkillParams(filters);
  params.set("bucket_seconds", String(filters.bucketSeconds));
  params.set("series_metric", filters.seriesMetric);
  for (const seriesId of filters.seriesIds ?? []) {
    params.append("series_id", seriesId);
  }
  return activityFetch<RoutingToolSkillActivity>(
    `/v1/organizations/${organizationId}/routing/activity/tools-skills?${params}`,
    { signal }
  );
}

export function getRoutingToolSkillDetail(
  organizationId: string,
  filters: RoutingToolSkillDetailFilters,
  signal?: AbortSignal
): Promise<RoutingToolSkillDetail> {
  const params = routingToolSkillParams(filters);
  params.set("bucket_seconds", String(filters.bucketSeconds));
  params.set("capability_id", filters.capabilityId);
  return activityFetch<RoutingToolSkillDetail>(
    `/v1/organizations/${organizationId}/routing/activity/tools-skills/detail?${params}`,
    { signal }
  );
}

export function getRoutingToolSkillInventory(
  organizationId: string,
  filters: RoutingToolSkillInventoryFilters,
  signal?: AbortSignal,
): Promise<RoutingToolSkillInventoryPage> {
  const params = routingToolSkillParams(filters);
  params.set("search", filters.search);
  params.set("sort_by", filters.sortBy);
  params.set("sort_direction", filters.sortDirection);
  params.set("limit", String(filters.limit));
  params.set("offset", String(filters.offset));
  return activityFetch<RoutingToolSkillInventoryPage>(
    `/v1/organizations/${organizationId}/routing/activity/tools-skills/inventory?${params}`,
    { signal },
  );
}

function routingToolSkillParams(
  filters: RoutingActivityQueryFilters & {
    mode: RoutingToolSkillMode;
    sourceProtocols: RoutingActivitySourceProtocol[];
  },
): URLSearchParams {
  const params = routingActivityParams(filters);
  params.set("mode", filters.mode);
  params.set("source_scope", activitySourceScopeParam(filters.sourceProtocols));
  return params;
}
