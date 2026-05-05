import { apiFetch } from "@/lib/api";

export type AdminUserSummary = {
  user_id: string;
  email: string;
  display_name: string | null;
  created_at: string;
  organization_count: number;
  agent_count: number;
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

export type AdminOverview = {
  users: AdminUserSummary[];
  organizations: AdminOrganizationSummary[];
  agents: AdminAgentSummary[];
};

export type AdminOrganizationSearch = {
  organizations: AdminOrganizationSummary[];
};

export type AdminOrganizationDetail = {
  organization: AdminOrganizationSummary;
  users: AdminUserSummary[];
  agents: AdminAgentSummary[];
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

export async function getAdminOverview(): Promise<AdminOverview> {
  return apiFetch<AdminOverview>("/v1/admin/overview");
}

export async function searchAdminOrganizations(
  query: string,
): Promise<AdminOrganizationSearch> {
  const params = new URLSearchParams({ q: query });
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
