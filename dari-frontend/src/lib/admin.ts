import { apiFetch } from "@/lib/api";

export type AdminUserSummary = {
  user_id: string;
  email: string | null;
  phone: string | null;
  display_name: string | null;
  created_at: string;
  total_cost_usd: string;
};

export type AdminOrganizationSummary = {
  id: string;
  name: string;
  slug: string;
  created_by_user_id: string;
  created_by_email: string | null;
  created_at: string;
  deleted_at: string | null;
  credit_granted_usd: string;
  credit_used_usd: string;
  credit_remaining_usd: string;
  billing_plan: "free" | "pro";
  complimentary_pro: boolean;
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

// What the organization pays for Dari Link; null where it has the standard
// terms.
export type AdminLinkTerms = {
  free_users_per_month: number | null;
  price_per_user_usd: string | null;
  standard_free_users_per_month: number;
  standard_price_per_user_usd: string;
};

export type AdminOrganizationDetail = {
  organization: AdminOrganizationSummary;
  users: AdminUserSummary[];
  routers: AdminRouterSummary[];
  link_terms: AdminLinkTerms;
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

export type AdminUserErasure = {
  user_id: string;
  erased_organization_ids: string[];
  left_organization_ids: string[];
  credentials_wiped: number;
  api_keys_revoked: number;
  routing_requests_deleted: number;
  blobs_deleted: number;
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

export async function updateAdminComplimentaryPro(
  organizationId: string,
  params: { enabled: boolean },
): Promise<AdminOrganizationSummary> {
  return apiFetch<AdminOrganizationSummary>(
    `/v1/admin/organizations/${encodeURIComponent(
      organizationId,
    )}/complimentary-pro`,
    {
      method: "PATCH",
      body: params,
    },
  );
}

export async function updateAdminLinkTerms(
  organizationId: string,
  params: {
    free_users_per_month: number | null;
    price_per_user_usd: string | null;
  },
): Promise<AdminLinkTerms> {
  return apiFetch<AdminLinkTerms>(
    `/v1/admin/organizations/${encodeURIComponent(organizationId)}/link-terms`,
    {
      method: "PUT",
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

export async function eraseAdminUser(
  userId: string,
  params: { confirm_email: string },
): Promise<AdminUserErasure> {
  return apiFetch<AdminUserErasure>(
    `/v1/admin/users/${encodeURIComponent(userId)}/erase`,
    {
      method: "POST",
      body: params,
    },
  );
}
