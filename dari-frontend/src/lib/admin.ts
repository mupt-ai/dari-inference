import { apiFetch } from "@/lib/api";
import type {
  RouterCustomConfig,
  RouterModelGroup,
  RouterTemplate,
  RoutingStrategy,
} from "@/lib/auth";
import type { ReasoningEffort } from "@/lib/reasoning";

type AdminUserSummary = {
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

type AdminAgentSummary = {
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

type RouterModelCatalogResponse = {
  groups: RouterModelGroup[];
};

export async function getAdminRouterModelCatalog(): Promise<RouterModelGroup[]> {
  const resp = await apiFetch<RouterModelCatalogResponse>(
    "/v1/admin/router-model-catalog",
  );
  return resp.groups;
}

export type RouterTemplateInput = {
  name: string;
  description: string | null;
  enabled_models: string[];
  eval_ids: string[];
  routing_strategy: RoutingStrategy;
  custom_config?: RouterCustomConfig;
  model_thinking_levels: Record<string, ReasoningEffort[]>;
  fast_models: string[];
  speculative_routing: boolean;
  primary_retries: number;
  model_fallback_enabled: boolean;
  fallback_requires_different_provider: boolean;
  personal_oauth_enabled: boolean;
  personal_oauth_fallback_enabled: boolean;
  eval_score_imputation: boolean;
};

type RouterTemplatesResponse = {
  templates: RouterTemplate[];
};

export async function listAdminRouterTemplates(): Promise<RouterTemplate[]> {
  const resp = await apiFetch<RouterTemplatesResponse>(
    "/v1/admin/router-templates",
  );
  return resp.templates;
}

export async function getAdminRouterTemplate(
  templateId: string,
): Promise<RouterTemplate> {
  return apiFetch<RouterTemplate>(
    `/v1/admin/router-templates/${encodeURIComponent(templateId)}`,
  );
}

export async function createAdminRouterTemplate(
  input: RouterTemplateInput,
): Promise<RouterTemplate> {
  return apiFetch<RouterTemplate>("/v1/admin/router-templates", {
    method: "POST",
    body: input,
  });
}

export async function updateAdminRouterTemplate(
  templateId: string,
  input: RouterTemplateInput,
): Promise<RouterTemplate> {
  return apiFetch<RouterTemplate>(
    `/v1/admin/router-templates/${encodeURIComponent(templateId)}`,
    { method: "PUT", body: input },
  );
}

export async function publishAdminRouterTemplate(
  templateId: string,
): Promise<RouterTemplate> {
  return apiFetch<RouterTemplate>(
    `/v1/admin/router-templates/${encodeURIComponent(templateId)}/publish`,
    { method: "POST" },
  );
}

export async function unpublishAdminRouterTemplate(
  templateId: string,
): Promise<RouterTemplate> {
  return apiFetch<RouterTemplate>(
    `/v1/admin/router-templates/${encodeURIComponent(templateId)}/unpublish`,
    { method: "POST" },
  );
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
