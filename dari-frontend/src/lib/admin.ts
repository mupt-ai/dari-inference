import { apiFetch } from "@/lib/api";
import type { RouterModelGroup } from "@/lib/auth";

export type AdminUserSummary = {
  user_id: string;
  email: string;
  display_name: string | null;
  created_at: string;
  session_count: number;
  total_cost_usd: string;
};

export type AdminOrganizationSummary = {
  id: string;
  name: string;
  slug: string;
  created_by_user_id: string;
  created_by_email: string;
  created_at: string;
  deleted_at: string | null;
  credit_granted_usd: string;
  credit_used_usd: string;
  credit_remaining_usd: string;
  outstanding_message_limit: number;
  agent_count: number;
  session_count: number;
};

export type AdminAgentSummary = {
  id: string;
  name: string;
  organization_id: string;
  organization_name: string;
  created_at: string;
  deleted_at: string | null;
  total_cost_usd: string;
  session_count: number;
};

export type AdminRouterSummary = {
  id: string;
  name: string;
  organization_id: string;
  created_at: string;
  updated_at: string;
  deleted_at: string | null;
  enabled_models: string[];
  providers: string[];
  routing_strategy: string;
  zdr: boolean;
};

export type AdminOrganizationSearch = {
  organizations: AdminOrganizationSummary[];
};

export type AdminOrganizationDetail = {
  organization: AdminOrganizationSummary;
  users: AdminUserSummary[];
  agents: AdminAgentSummary[];
  routers: AdminRouterSummary[];
};

export type AdminCreditGrant = {
  id: string;
  organization_id: string;
  amount_usd: string;
  note: string | null;
  expires_at: string | null;
  created_at: string;
  created_by_user_id: string;
};

export type AdminRouterModelInput = {
  id: string;
  provider: string;
  provider_label?: string | null;
  display_name: string;
  native_model_id?: string | null;
  base_url?: string | null;
  api?: string | null;
  context_window?: number | null;
  supports_managed_key?: boolean;
  cost: {
    input: number;
    output: number;
    cached_input?: number | null;
    cache_write?: number | null;
  };
};

type RouterModelCatalogResponse = {
  groups: RouterModelGroup[];
};

export async function getAdminRouterModelCatalog(): Promise<RouterModelGroup[]> {
  const resp = await apiFetch<RouterModelCatalogResponse>(
    "/v1/admin/router-model-catalog",
  );
  return resp.groups;
}

export async function updateAdminRouterModelCatalog(
  models: AdminRouterModelInput[],
): Promise<RouterModelGroup[]> {
  const resp = await apiFetch<RouterModelCatalogResponse>(
    "/v1/admin/router-model-catalog",
    {
      method: "PUT",
      body: { models },
    },
  );
  return resp.groups;
}

export async function searchAdminOrganizations(
  query: string,
  options: { includeDeleted?: boolean } = {},
): Promise<AdminOrganizationSearch> {
  const params = new URLSearchParams({ q: query });
  if (options.includeDeleted) {
    params.set("include_deleted", "true");
  }
  return apiFetch<AdminOrganizationSearch>(
    `/v1/admin/organizations/search?${params.toString()}`,
  );
}

export async function getAdminOrganizationDetail(
  organizationId: string,
): Promise<AdminOrganizationDetail> {
  return apiFetch<AdminOrganizationDetail>(
    `/v1/admin/organizations/${encodeURIComponent(organizationId)}`,
  );
}

export async function updateAdminOrganizationLimits(
  organizationId: string,
  params: { outstanding_message_limit: number },
): Promise<AdminOrganizationSummary> {
  return apiFetch<AdminOrganizationSummary>(
    `/v1/admin/organizations/${encodeURIComponent(organizationId)}/limits`,
    {
      method: "PATCH",
      body: params,
    },
  );
}

export async function updateAdminRouterRetention(
  organizationId: string,
  routerId: string,
  params: { zdr: boolean },
): Promise<AdminRouterSummary> {
  return apiFetch<AdminRouterSummary>(
    `/v1/admin/organizations/${encodeURIComponent(
      organizationId,
    )}/routers/${encodeURIComponent(routerId)}/retention`,
    {
      method: "PATCH",
      body: params,
    },
  );
}

export type PublicBenchmarkSourceId =
  | "artificial_analysis"
  | "scale_ai"
  | "vals_ai";

export type AdminPublicBenchmarkAlias = {
  id: string;
  source_id: PublicBenchmarkSourceId;
  eval_id: string | null;
  upstream_label: string;
  dari_model_slug: string;
  priority: number;
  notes: string | null;
  created_by_user_id: string | null;
  updated_by_user_id: string | null;
  created_at: string;
  updated_at: string;
};

export type AdminCreatePublicBenchmarkAliasInput = {
  source_id: PublicBenchmarkSourceId;
  eval_id: string | null;
  upstream_label: string;
  dari_model_slug: string;
  priority: number;
  notes: string | null;
};

export type AdminUpdatePublicBenchmarkAliasInput = {
  dari_model_slug: string;
  priority: number;
  notes: string | null;
};

export type AdminPublicBenchmarkSyncResult = {
  eval_id: string;
  score_count: number;
  inactive_score_count: number;
  skipped: boolean;
  error: string | null;
  unmapped_labels: string[];
};

type AdminPublicBenchmarkAliasListResponse = {
  aliases: AdminPublicBenchmarkAlias[];
};

type AdminPublicBenchmarkSyncResponse = {
  results: AdminPublicBenchmarkSyncResult[];
};

export async function listAdminPublicBenchmarkAliases(
  sourceId?: PublicBenchmarkSourceId,
): Promise<AdminPublicBenchmarkAlias[]> {
  const query = sourceId
    ? `?${new URLSearchParams({ source_id: sourceId }).toString()}`
    : "";
  const resp = await apiFetch<AdminPublicBenchmarkAliasListResponse>(
    `/v1/admin/public-benchmarks/aliases${query}`,
  );
  return resp.aliases;
}

export async function createAdminPublicBenchmarkAlias(
  input: AdminCreatePublicBenchmarkAliasInput,
): Promise<AdminPublicBenchmarkAlias> {
  return apiFetch<AdminPublicBenchmarkAlias>(
    "/v1/admin/public-benchmarks/aliases",
    { method: "POST", body: input },
  );
}

export async function updateAdminPublicBenchmarkAlias(
  aliasId: string,
  input: AdminUpdatePublicBenchmarkAliasInput,
): Promise<AdminPublicBenchmarkAlias> {
  return apiFetch<AdminPublicBenchmarkAlias>(
    `/v1/admin/public-benchmarks/aliases/${encodeURIComponent(aliasId)}`,
    { method: "PATCH", body: input },
  );
}

export async function deleteAdminPublicBenchmarkAlias(
  aliasId: string,
): Promise<void> {
  await apiFetch<undefined>(
    `/v1/admin/public-benchmarks/aliases/${encodeURIComponent(aliasId)}`,
    { method: "DELETE" },
  );
}

export async function runAdminPublicBenchmarkSync(): Promise<
  AdminPublicBenchmarkSyncResult[]
> {
  const resp = await apiFetch<AdminPublicBenchmarkSyncResponse>(
    "/v1/admin/public-benchmarks/sync",
    { method: "POST" },
  );
  return resp.results;
}

export async function grantAdminCredits(params: {
  organization_id: string;
  amount_usd: string;
  note?: string | null;
  expires_at?: string | null;
}): Promise<AdminCreditGrant> {
  return apiFetch<AdminCreditGrant>("/v1/admin/credits", {
    method: "POST",
    body: params,
  });
}
