import { apiFetch } from "@/lib/api";

type AdminUserSummary = {
  user_id: string;
  email: string;
  display_name: string | null;
  created_at: string;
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
  billing_plan: "free" | "pro";
  personal_subscriptions_enabled: boolean;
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

export async function updateAdminPersonalSubscriptions(
  organizationId: string,
  params: { enabled: boolean },
): Promise<AdminOrganizationSummary> {
  return apiFetch<AdminOrganizationSummary>(
    `/v1/admin/organizations/${encodeURIComponent(
      organizationId,
    )}/personal-subscriptions`,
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
