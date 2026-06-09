import { apiFetch } from "@/lib/api";
import type { UserAccessStatus } from "@/lib/auth";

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

export type AdminAccessUser = {
  user_id: string;
  email: string;
  display_name: string | null;
  access_status: UserAccessStatus;
  created_at: string;
  access_granted_at: string | null;
  access_granted_by_user_id: string | null;
};

export type AdminAccessUsers = {
  users: AdminAccessUser[];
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

export type AdminAccessStatusFilter = UserAccessStatus | "all";

export async function searchAdminAccessUsers(
  query: string,
  options: { accessStatus?: AdminAccessStatusFilter } = {},
): Promise<AdminAccessUser[]> {
  const params = new URLSearchParams({ q: query });
  const accessStatus = options.accessStatus ?? "all";
  if (accessStatus !== "all") {
    params.set("access_status", accessStatus);
  }
  const resp = await apiFetch<AdminAccessUsers>(
    `/v1/admin/access/users?${params.toString()}`,
  );
  return resp.users;
}

export async function grantAdminUserAccess(
  userId: string,
): Promise<AdminAccessUser> {
  return apiFetch<AdminAccessUser>(
    `/v1/admin/access/users/${encodeURIComponent(userId)}/grant`,
    { method: "POST" },
  );
}

export async function revokeAdminUserAccess(
  userId: string,
): Promise<AdminAccessUser> {
  return apiFetch<AdminAccessUser>(
    `/v1/admin/access/users/${encodeURIComponent(userId)}/revoke`,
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
