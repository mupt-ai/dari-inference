import { useCallback, useEffect, useState } from "react";
import type { Session } from "@supabase/supabase-js";

import { apiFetch } from "@/lib/api";
import { getSupabaseClient, resetSupabaseClient } from "@/lib/supabase";

export type OrganizationRole = "owner" | "admin" | "member";
export type UserAccessStatus = "pending" | "approved";

export type Organization = {
  id: string;
  name: string;
  slug: string;
  role: OrganizationRole;
  created_at: string;
  outstanding_message_limit: number;
  is_personal: boolean;
};

export type OrganizationMember = {
  user_id: string;
  email: string;
  display_name: string | null;
  role: OrganizationRole;
  created_at: string;
};

export type OrganizationInvitation = {
  id: string;
  email: string;
  role: OrganizationRole;
  created_at: string;
  accepted_at: string | null;
  revoked_at: string | null;
};

export type BootstrappedUser = {
  user_id: string;
  email: string;
  display_name: string | null;
  access_status: UserAccessStatus;
  organizations: Organization[];
  is_admin: boolean;
};

export async function bootstrapUser(): Promise<BootstrappedUser> {
  return apiFetch<BootstrappedUser>("/v1/me/bootstrap", { method: "POST" });
}

type OrganizationsResponse = {
  organizations: Organization[];
};

export async function listOrganizations(): Promise<Organization[]> {
  const resp = await apiFetch<OrganizationsResponse>("/v1/organizations");
  return resp.organizations;
}

export async function getOrganization(
  organizationId: string
): Promise<Organization> {
  return apiFetch<Organization>(
    `/v1/organizations/${encodeURIComponent(organizationId)}`
  );
}

export async function createOrganization(name: string): Promise<Organization> {
  return apiFetch<Organization>("/v1/organizations", {
    method: "POST",
    body: { name },
  });
}

export async function deleteOrganization(
  organizationId: string
): Promise<Organization> {
  return apiFetch<Organization>(`/v1/organizations/${organizationId}`, {
    method: "DELETE",
  });
}

type OrganizationMembersResponse = {
  members: OrganizationMember[];
};

export async function listOrganizationMembers(
  organizationId: string
): Promise<OrganizationMember[]> {
  const resp = await apiFetch<OrganizationMembersResponse>(
    `/v1/organizations/${organizationId}/members`
  );
  return resp.members;
}

export async function inviteOrganizationMember(
  organizationId: string,
  email: string,
  role: OrganizationRole
): Promise<OrganizationInvitation> {
  return apiFetch<OrganizationInvitation>(
    `/v1/organizations/${organizationId}/invitations`,
    { method: "POST", body: { email, role } }
  );
}

export async function acceptOrganizationInvitation(
  invitationId: string
): Promise<Organization> {
  return apiFetch<Organization>(
    `/v1/organizations/invitations/${encodeURIComponent(invitationId)}/accept`,
    { method: "POST" }
  );
}

export async function deleteAgent(
  organizationId: string,
  agentId: string
): Promise<{ id: string; name: string; deleted_at: string | null }> {
  return apiFetch<{ id: string; name: string; deleted_at: string | null }>(
    `/v1/organizations/${organizationId}/agents/${agentId}`,
    { method: "DELETE" }
  );
}

export type OrganizationApiKeyKind = "manual" | "managed_cli";

export type OrganizationApiKey = {
  id: string;
  label: string;
  key_prefix: string;
  key_kind: OrganizationApiKeyKind;
  scopes: string[];
  created_by_user_id: string;
  created_for_user_id: string | null;
  device_name: string | null;
  created_at: string;
  last_used_at: string | null;
  expires_at: string | null;
  revoked_at: string | null;
};

export type IssuedOrganizationApiKey = OrganizationApiKey & { api_key: string };

export type ProviderKeySource = "user" | "managed";

export type RouterModelCost = {
  input: number;
  output: number;
};

export type RouterModel = {
  id: string;
  provider: string;
  display_name: string;
  cost: RouterModelCost;
};

export type RouterModelGroup = {
  provider: string;
  provider_label: string;
  models: RouterModel[];
};

export type EvalVisibility = "global" | "organization";
export type EvalSourceKind = "dari_curated" | "user_upload";

export type RouterEvalSummary = {
  id: string;
  name: string;
  description: string | null;
  min_score: number;
  max_score: number;
  visibility: EvalVisibility;
  source_kind: EvalSourceKind;
  row_count: number;
};

export type RoutingStrategy = "slm" | "heuristic";

export type RouterHeuristicConfig = {
  performance_weight: number;
  price_weight: number;
  eval_weights: Record<string, number>;
};

export type Router = {
  id: string;
  name: string;
  enabled_models: string[];
  providers: string[];
  provider_key_sources: Record<string, ProviderKeySource>;
  zdr: boolean;
  evals: RouterEvalSummary[];
  routing_strategy: RoutingStrategy;
  heuristic_config: RouterHeuristicConfig | null;
  created_by_user_id: string;
  created_at: string;
  updated_at: string;
  deleted_at: string | null;
};

export type AgentModelBackend =
  | { kind: "direct"; router_id?: null }
  | { kind: "router"; router_id: string };

export type AgentModelBackendResponse = {
  agent_id: string;
  active_version_id: string;
  backend: AgentModelBackend;
  direct_model: {
    provider: string | null;
    model: string;
    llm_id: string | null;
  } | null;
};

export type EvalScore = {
  id: string;
  row_index: number;
  model_id: string;
  score: number;
  notes: string | null;
  metadata_json: Record<string, unknown>;
  created_at: string;
};

export type EvalScoreInput = {
  model_id: string;
  score: number;
  notes?: string | null;
  metadata_json?: Record<string, unknown>;
};

export type EvalSummary = {
  id: string;
  name: string;
  description: string | null;
  min_score: number;
  max_score: number;
  visibility: EvalVisibility;
  source_kind: EvalSourceKind;
  source_url: string | null;
  organization_id: string | null;
  created_by_user_id: string | null;
  row_count: number;
  created_at: string;
  updated_at: string;
  deleted_at: string | null;
};

export type Eval = EvalSummary & {
  scores: EvalScore[];
};

type ApiKeysResponse = {
  api_keys: OrganizationApiKey[];
};

export async function listApiKeys(
  organizationId: string
): Promise<OrganizationApiKey[]> {
  const resp = await apiFetch<ApiKeysResponse>(
    `/v1/organizations/${organizationId}/api-keys`
  );
  return resp.api_keys;
}

export async function createApiKey(
  organizationId: string,
  label: string,
  scopes: string[] = ["platform"]
): Promise<IssuedOrganizationApiKey> {
  return apiFetch<IssuedOrganizationApiKey>(
    `/v1/organizations/${organizationId}/api-keys`,
    { method: "POST", body: { label, scopes } }
  );
}

export async function revokeApiKey(
  organizationId: string,
  apiKeyId: string
): Promise<OrganizationApiKey> {
  return apiFetch<OrganizationApiKey>(
    `/v1/organizations/${organizationId}/api-keys/${apiKeyId}`,
    { method: "DELETE" }
  );
}

type RoutersResponse = {
  routers: Router[];
};

type RouterModelCatalogResponse = {
  groups: RouterModelGroup[];
};

export async function listRouters(organizationId: string): Promise<Router[]> {
  const resp = await apiFetch<RoutersResponse>(
    `/v1/organizations/${organizationId}/routers`
  );
  return resp.routers;
}

export async function getRouter(organizationId: string, routerId: string): Promise<Router> {
  return apiFetch<Router>(
    `/v1/organizations/${organizationId}/routers/${routerId}`
  );
}

export async function listRouterModelCatalog(
  organizationId: string
): Promise<RouterModelGroup[]> {
  const resp = await apiFetch<RouterModelCatalogResponse>(
    `/v1/organizations/${organizationId}/routers/model-catalog`
  );
  return resp.groups;
}

export async function createRouter(
  organizationId: string,
  payload: {
    name: string;
    enabled_models: string[];
    provider_keys: Record<string, string>;
    provider_key_sources?: Record<string, ProviderKeySource>;
    zdr?: boolean;
    eval_ids?: string[];
    routing_strategy?: RoutingStrategy;
    heuristic_config?: RouterHeuristicConfig;
  }
): Promise<Router> {
  return apiFetch<Router>(`/v1/organizations/${organizationId}/routers`, {
    method: "POST",
    body: payload,
  });
}

export async function updateRouter(
  organizationId: string,
  routerId: string,
  payload: {
    name: string;
    enabled_models: string[];
    provider_keys: Record<string, string>;
    provider_key_sources?: Record<string, ProviderKeySource>;
    zdr?: boolean;
    eval_ids?: string[];
    routing_strategy?: RoutingStrategy;
    heuristic_config?: RouterHeuristicConfig;
  }
): Promise<Router> {
  return apiFetch<Router>(`/v1/organizations/${organizationId}/routers/${routerId}`, {
    method: "PUT",
    body: payload,
  });
}

export async function deleteRouter(
  organizationId: string,
  routerId: string
): Promise<Router> {
  return apiFetch<Router>(`/v1/organizations/${organizationId}/routers/${routerId}`, {
    method: "DELETE",
  });
}

export async function getAgentModelBackend(
  organizationId: string,
  agentId: string
): Promise<AgentModelBackendResponse> {
  return apiFetch<AgentModelBackendResponse>(
    `/v1/organizations/${organizationId}/agents/${agentId}/model-backend`
  );
}

export async function updateAgentModelBackend(
  organizationId: string,
  agentId: string,
  backend: AgentModelBackend
): Promise<AgentModelBackendResponse> {
  return apiFetch<AgentModelBackendResponse>(
    `/v1/organizations/${organizationId}/agents/${agentId}/model-backend`,
    { method: "PUT", body: backend }
  );
}

type EvalsResponse = {
  evals: EvalSummary[];
};

export async function listEvals(organizationId: string): Promise<EvalSummary[]> {
  const resp = await apiFetch<EvalsResponse>(
    `/v1/organizations/${organizationId}/evals`
  );
  return resp.evals;
}

export async function getEval(
  organizationId: string,
  evalId: string
): Promise<Eval> {
  return apiFetch<Eval>(
    `/v1/organizations/${organizationId}/evals/${evalId}`
  );
}

type EvalMutationPayload = {
  name: string;
  description?: string | null;
  min_score: number;
  max_score: number;
};

export async function createEval(
  organizationId: string,
  payload: EvalMutationPayload & { scores?: EvalScoreInput[] }
): Promise<Eval> {
  return apiFetch<Eval>(`/v1/organizations/${organizationId}/evals`, {
    method: "POST",
    body: payload,
  });
}

export async function updateEval(
  organizationId: string,
  evalId: string,
  payload: EvalMutationPayload
): Promise<Eval> {
  return apiFetch<Eval>(`/v1/organizations/${organizationId}/evals/${evalId}`, {
    method: "PUT",
    body: payload,
  });
}

export async function deleteEval(
  organizationId: string,
  evalId: string
): Promise<Eval> {
  return apiFetch<Eval>(`/v1/organizations/${organizationId}/evals/${evalId}`, {
    method: "DELETE",
  });
}

export async function replaceEvalScores(
  organizationId: string,
  evalId: string,
  scores: EvalScoreInput[]
): Promise<Eval> {
  return apiFetch<Eval>(
    `/v1/organizations/${organizationId}/evals/${evalId}/scores`,
    { method: "PUT", body: { scores } }
  );
}

export async function appendEvalScores(
  organizationId: string,
  evalId: string,
  scores: EvalScoreInput[]
): Promise<Eval> {
  return apiFetch<Eval>(
    `/v1/organizations/${organizationId}/evals/${evalId}/scores`,
    { method: "POST", body: { scores } }
  );
}

export type AuthState =
  | { status: "loading" }
  | { status: "error"; message: string; retry: () => void }
  | { status: "signed_out" }
  | { status: "signed_in"; session: Session };

export function useAuthState(): AuthState {
  const [state, setState] = useState<AuthState>({ status: "loading" });
  const [attempt, setAttempt] = useState(0);
  const retry = useCallback(() => {
    resetSupabaseClient();
    setState({ status: "loading" });
    setAttempt((value) => value + 1);
  }, []);

  useEffect(() => {
    let cancelled = false;
    let unsubscribe: (() => void) | null = null;

    (async () => {
      try {
        const client = await getSupabaseClient();
        const { data } = await client.auth.getSession();
        if (cancelled) return;
        setState(
          data.session
            ? { status: "signed_in", session: data.session }
            : { status: "signed_out" }
        );
        const sub = client.auth.onAuthStateChange((_event, session) => {
          setState(
            session
              ? { status: "signed_in", session }
              : { status: "signed_out" }
          );
        });
        unsubscribe = () => sub.data.subscription.unsubscribe();
      } catch (error) {
        if (cancelled) return;
        setState({
          status: "error",
          message:
            error instanceof Error
              ? error.message
              : "Failed to initialize authentication.",
          retry,
        });
      }
    })();

    return () => {
      cancelled = true;
      if (unsubscribe) unsubscribe();
    };
  }, [attempt, retry]);

  return state;
}
