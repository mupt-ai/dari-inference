import { useCallback, useEffect, useState } from "react";
import type { Session } from "@supabase/supabase-js";

import { apiFetch } from "@/lib/api";
import type { ReasoningEffort } from "@/lib/reasoning";
import { getSupabaseClient, resetSupabaseClient } from "@/lib/supabase";

export type OrganizationRole = "owner" | "admin" | "member";

export type Organization = {
  id: string;
  name: string;
  slug: string;
  role: OrganizationRole;
  created_at: string;
  is_personal: boolean;
};

export type OrganizationMember = {
  user_id: string;
  email: string;
  display_name: string | null;
  role: OrganizationRole;
  created_at: string;
  is_personal_owner: boolean;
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
  organizationId: string,
): Promise<Organization> {
  return apiFetch<Organization>(
    `/v1/organizations/${encodeURIComponent(organizationId)}`,
  );
}

export async function createOrganization(name: string): Promise<Organization> {
  return apiFetch<Organization>("/v1/organizations", {
    method: "POST",
    body: { name },
  });
}

export async function updateOrganization(
  organizationId: string,
  name: string,
): Promise<Organization> {
  return apiFetch<Organization>(
    `/v1/organizations/${encodeURIComponent(organizationId)}`,
    { method: "PATCH", body: { name } },
  );
}

export async function deleteOrganization(
  organizationId: string,
): Promise<Organization> {
  return apiFetch<Organization>(`/v1/organizations/${organizationId}`, {
    method: "DELETE",
  });
}

type OrganizationMembersResponse = {
  members: OrganizationMember[];
};

export async function listOrganizationMembers(
  organizationId: string,
): Promise<OrganizationMember[]> {
  const resp = await apiFetch<OrganizationMembersResponse>(
    `/v1/organizations/${organizationId}/members`,
  );
  return resp.members;
}

export async function updateOrganizationMemberRole(
  organizationId: string,
  memberUserId: string,
  role: OrganizationRole,
  expectedRole: OrganizationRole,
): Promise<OrganizationMember> {
  return apiFetch<OrganizationMember>(
    `/v1/organizations/${encodeURIComponent(organizationId)}/members/${encodeURIComponent(memberUserId)}`,
    {
      method: "PATCH",
      body: { role, expected_role: expectedRole },
    },
  );
}

export async function inviteOrganizationMember(
  organizationId: string,
  email: string,
  role: OrganizationRole,
): Promise<OrganizationInvitation> {
  return apiFetch<OrganizationInvitation>(
    `/v1/organizations/${organizationId}/invitations`,
    { method: "POST", body: { email, role } },
  );
}

export async function acceptOrganizationInvitation(
  invitationId: string,
): Promise<Organization> {
  return apiFetch<Organization>(
    `/v1/organizations/invitations/${encodeURIComponent(invitationId)}/accept`,
    { method: "POST" },
  );
}

export type OrganizationCredential = {
  id: string;
  name: string;
  label: string | null;
  provider: string | null;
  auth_scheme:
    | "api_key"
    | "aws_sigv4"
    | "aws_assume_role"
    | "azure_api_key"
    | "oauth"
    | null;
  safe_metadata: Record<string, string>;
  payload_version: number;
  credential_kind: "secret" | "oauth";
  credential_scope: "organization" | "user";
  owner_user_id: string | null;
  oauth_provider: SubscriptionOAuthProvider | null;
  created_by_user_id: string;
  updated_by_user_id: string;
  created_at: string;
  updated_at: string;
  last_used_at: string | null;
  // Set while the provider refuses this subscription (usage limit); routers
  // run its models with API fallback on their API credential meanwhile.
  unavailable_until: string | null;
  unavailable_reason: string | null;
  // Models at their own usage limit on this subscription (such as a weekly
  // per-model cap) while the plan still serves the rest; routing skips each
  // until its reset. Only active holds, sorted by model. An API older than
  // model holds omits it.
  model_holds?: SubscriptionModelHold[];
  // The one subscription for its provider that routing uses now; the next one
  // in connection order takes over when it reaches its usage limit.
  subscription_active: boolean;
  // Codex and Claude Code only: when every subscription for the provider is
  // exhausted, Dari may spend one of this account's banked limit resets.
  auto_redeem_resets: boolean;
  deleted_at: string | null;
  // How much of its quota the plan last reported used (0 to 1), until its
  // tightest window resets.
  usage: SubscriptionUsage | null;
};

export type SubscriptionModelHold = {
  model: string;
  // The model's catalog name; an unlisted model keeps its id.
  display_name: string;
  unavailable_until: string;
  reason: string;
};

export type SubscriptionUsageWindow = {
  // What to call it on screen: "5 Hour", "Weekly", "Claude Fable Weekly".
  label: string;
  model_family?: "fable" | null;
  minutes: number;
  utilization: number;
  resets_at: string;
};

// `utilization` and `resets_at` are the tightest window's; `windows` lists
// every window that has not reset, shortest first.
export type SubscriptionUsage = {
  utilization: number;
  resets_at: string;
  windows: SubscriptionUsageWindow[];
};

export type SubscriptionOAuthProvider =
  | "openai_codex"
  | "anthropic_claude_code"
  | "github_copilot"
  | "xai_grok"
  | "meta_muse"
  | "opencode_go"
  | "vercel_token_pass";

export type SubscriptionOAuthStart = {
  provider: SubscriptionOAuthProvider;
  session_token: string;
  authorization_url: string;
  user_code?: string | null;
  expires_at: string;
};

export type AwsAssumeRoleProviderAuth = {
  type: "aws_assume_role";
  role_arn: string;
  region: string;
};

// Trust-policy inputs for AWS Role credentials: the Dari principal that calls
// AssumeRole and the External ID it presents for this organization.
export type AwsAssumeRoleTrust = {
  principal_arn: string;
  external_id: string;
};

// The resource origin (https://<resource>.services.ai.azure.com); Dari
// appends the OpenAI or Anthropic path per model.
export type AzureApiKeyProviderAuth = {
  type: "azure_api_key";
  api_key: string;
  endpoint: string;
};

export type ProviderCredentialAuth =
  | { type: "api_key"; api_key: string }
  | AwsSigV4ProviderAuth
  | AwsAssumeRoleProviderAuth
  | AzureApiKeyProviderAuth;

export type CreateProviderCredentialInput = {
  label: string;
  provider: string;
  auth: ProviderCredentialAuth;
};

export type UpdateProviderCredentialInput = {
  label: string;
  auth?: ProviderCredentialAuth;
  region?: string;
  endpoint?: string;
};

type OrganizationApiKeyKind = "manual" | "managed_cli";
export type OrganizationApiKeyType = "management" | "routing";
export type CreatableOrganizationApiKeyType = OrganizationApiKeyType;

export type OrganizationApiKey = {
  id: string;
  label: string;
  key_prefix: string;
  key_kind: OrganizationApiKeyKind;
  key_type: OrganizationApiKeyType;
  created_by_user_id: string;
  created_for_user_id: string | null;
  attributed_to_user_id: string | null;
  device_name: string | null;
  created_at: string;
  last_used_at: string | null;
  expires_at: string | null;
  revoked_at: string | null;
};

export type IssuedOrganizationApiKey = OrganizationApiKey & { api_key: string };

export type ProviderKeySource = "user" | "managed";

export type AwsSigV4ProviderAuth = {
  type: "aws_sigv4";
  access_key_id: string;
  secret_access_key: string;
  session_token?: string;
  region: string;
};

export type ProviderAuthSummary = {
  type: "aws_sigv4" | "aws_assume_role";
  region: string;
  role_arn?: string | null;
};
// What served a request. A router is configured with a user or managed key,
// but a personal Codex/Claude Code plan can serve the call instead, and that
// traffic is not billed per token.
export type ResolvedProviderKeySource = ProviderKeySource | "subscription";

type RouterModelCost = {
  input: number;
  output: number;
  cached_input?: number | null;
  cache_write?: number | null;
};

export type RouterModel = {
  id: string;
  provider: string;
  default_provider?: string | null;
  provider_label?: string | null;
  display_name: string;
  cost: RouterModelCost;
  deprecated?: boolean;
  native_model_id?: string | null;
  base_url?: string | null;
  credential_id?: string | null;
  context_window?: number | null;
  standard_context_limit?: number | null;
  max_output_tokens?: number | null;
  supported_thinking_levels?: ReasoningEffort[] | null;
  default_thinking_level?: ReasoningEffort | null;
  average_output_tokens?: Partial<Record<ReasoningEffort, number>> | null;
  api?: string | null;
  custom?: boolean;
  supports_managed_key?: boolean;
  supports_fast_mode?: boolean;
  fast_mode_cost?: RouterModelCost | null;
};

export type RouterModelGroup = {
  provider: string;
  provider_label: string;
  supports_managed_key?: boolean;
  custom?: boolean;
  models: RouterModel[];
};

export type RoutingStrategy = "dari" | "custom";

// A pinned role is served that model directly; null routes it.
export type RouterRoleModels = {
  main: string | null;
  subagent: string | null;
};

// Text appended to the end of each role's system prompt; null adds none.
export type RouterRolePrompts = {
  main: string | null;
  subagent: string | null;
};

export type RouterCustomRule = {
  when: string;
  use: string;
  thinking_level: ReasoningEffort | null;
};

export type RouterCustomConfig = { rules: RouterCustomRule[] };

export type Router = {
  id: string;
  name: string;
  client_key: string | null;
  is_default: boolean;
  // Coding agents assigned to this router.
  coding_agents: CodingAgent[];
  enabled_models: string[];
  model_providers: Record<string, string>;
  providers: string[];
  provider_key_sources: Record<string, ResolvedProviderKeySource>;
  provider_credential_ids: Record<string, string>;
  provider_auth?: Record<string, ProviderAuthSummary>;
  zdr: boolean;
  speculative_routing: boolean;
  session_pinning: boolean;
  native_compaction: boolean;
  primary_retries: number;
  // Providers served by the attributed user's personal subscription; their
  // provider key source is the API credential behind it.
  subscription_providers: string[];
  // Models that keep running on that API credential while the subscription
  // is unavailable; the rest pause until it is back.
  subscription_api_fallback_models: string[];
  eval_score_imputation: boolean;
  image_capability_filtering: boolean;
  allow_long_context?: boolean;
  lease_context_enabled: boolean;
  selector_image_input_enabled: boolean;
  routing_strategy: RoutingStrategy;
  custom_config: RouterCustomConfig | null;
  role_models: RouterRoleModels;
  role_prompts: RouterRolePrompts;
  model_thinking_levels: Record<string, ReasoningEffort[]>;
  model_output_token_overrides: Record<
    string,
    Partial<Record<ReasoningEffort, number>>
  >;
  fast_models: string[];
  created_by_user_id: string;
  created_at: string;
  updated_at: string;
  deleted_at: string | null;
};

type RouterRequestStatus =
  "completed" | "provider_error" | "selector_error" | "aborted";

export type RouterRequestUsage = {
  input_tokens: number | null;
  cache_read_tokens: number | null;
  cache_write_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
  input_cost_usd: string | null;
  cache_read_cost_usd: string | null;
  cache_write_cost_usd: string | null;
  output_cost_usd: string | null;
  total_cost_usd: string | null;
  pricing_known: boolean | null;
};

type RouterRequestSelector = {
  model: string | null;
  candidate_models: unknown;
  evals: unknown;
  cost_estimates: unknown;
  previous_model: string | null;
  reason: string | null;
  usage: RouterRequestUsage | null;
};

type RouterRequestProvider = {
  stop_reason: string | null;
  usage: RouterRequestUsage | null;
};

type RouterRequestStoredContent = {
  client_request: boolean;
  client_response: boolean;
  selector_prompt: boolean;
  selector_output: boolean;
};

export type RouterRequest = {
  id: string;
  api_key_id: string | null;
  attributed_user_id: string | null;
  routing_strategy: RoutingStrategy;
  prefix_match_depth: number | null;
  prefix_warm_tokens: number | null;
  stream: boolean;
  zdr: boolean;
  status: RouterRequestStatus;
  error_code: string | null;
  error_message: string | null;
  message_count: number;
  has_tools: boolean;
  request_metadata: Record<string, unknown>;
  selected_model: string | null;
  selected_reasoning_effort: ReasoningEffort | null;
  selected_provider: string | null;
  provider_key_source: ResolvedProviderKeySource | null;
  selector: RouterRequestSelector | null;
  decision_details: Record<string, unknown>;
  provider: RouterRequestProvider | null;
  stored_content: RouterRequestStoredContent;
  client_request_format: "chat_projection_v1" | "interaction_request_v1" | null;
  selector_latency_ms: number | null;
  provider_latency_ms: number | null;
  total_latency_ms: number | null;
  received_at: string;
  completed_at: string | null;
  created_at: string;
};

export type RouterRequestsPage = {
  requests: RouterRequest[];
  limit: number;
  offset: number;
  next_offset: number | null;
};

export type EvalScore = {
  id: string;
  row_index: number;
  model_id: string;
  score: number;
  notes: string | null;
  thinking_level?: ReasoningEffort | null;
  metadata_json: Record<string, unknown>;
  created_at: string;
};

export type EvalScoreInput = {
  model_id: string;
  score: number;
  notes?: string | null;
  thinking_level?: ReasoningEffort | null;
  metadata_json?: Record<string, unknown>;
};

export type EvalPick = {
  model_id: string;
  thinking_level: ReasoningEffort | null;
  score: number;
  cost_per_task_usd: number | null;
  roles: Array<"lowest_cost" | "best_score">;
};

export type EvalSummary = {
  id: string;
  name: string;
  description: string | null;
  min_score: number;
  max_score: number;
  source_url: string | null;
  source_name: string | null;
  organization_id: string | null;
  created_by_user_id: string | null;
  row_count: number;
  models: Array<{ model_id: string; thinking_levels: ReasoningEffort[] }>;
  picks: EvalPick[];
  created_at: string;
  updated_at: string;
  deleted_at: string | null;
};

export type Eval = EvalSummary & {
  scores: EvalScore[];
};

// A plan connected on the user's own computer: its gateway holds the token
// and runs it, and reports only this metadata. Managed with the CLI there.
export type LocalSubscription = {
  id: string;
  gateway_id: string;
  gateway_name: string;
  local_id: string;
  provider: SubscriptionOAuthProvider;
  label: string | null;
  account_email: string | null;
  plan: string | null;
  connected_at: string;
  updated_at: string;
  last_used_at: string | null;
  unavailable_until: string | null;
  unavailable_reason: string | null;
  model_holds: SubscriptionModelHold[];
  usage: SubscriptionUsage | null;
};

export type CredentialsResponse = {
  credentials: OrganizationCredential[];
  local_subscriptions: LocalSubscription[];
  // False until the organization is on the Autorouting plan.
  autorouting_allowed: boolean;
  // Null when this deployment cannot assume customer roles.
  aws_assume_role: AwsAssumeRoleTrust | null;
};

// `refreshUsage` reads OpenCode Go plan usage again when the last reading is
// stale; Go reports usage only when asked.
export async function listCredentials(
  organizationId: string,
  { refreshUsage = false }: { refreshUsage?: boolean } = {},
): Promise<CredentialsResponse> {
  return apiFetch<CredentialsResponse>(
    `/v1/organizations/${organizationId}/credentials${refreshUsage ? "?refresh_usage=true" : ""}`,
  );
}

export async function createProviderCredential(
  organizationId: string,
  payload: CreateProviderCredentialInput,
): Promise<OrganizationCredential> {
  return apiFetch<OrganizationCredential>(
    `/v1/organizations/${organizationId}/credentials/provider-credentials`,
    { method: "POST", body: payload },
  );
}

export async function updateProviderCredential(
  organizationId: string,
  credentialId: string,
  payload: UpdateProviderCredentialInput,
): Promise<OrganizationCredential> {
  return apiFetch<OrganizationCredential>(
    `/v1/organizations/${organizationId}/credentials/provider-credentials/${encodeURIComponent(credentialId)}`,
    { method: "PUT", body: payload },
  );
}

export async function deleteProviderCredential(
  organizationId: string,
  credentialId: string,
): Promise<OrganizationCredential> {
  return apiFetch<OrganizationCredential>(
    `/v1/organizations/${organizationId}/credentials/provider-credentials/${encodeURIComponent(credentialId)}`,
    { method: "DELETE" },
  );
}

export async function deleteSubscriptionCredential(
  organizationId: string,
  name: string,
): Promise<OrganizationCredential> {
  return apiFetch<OrganizationCredential>(
    `/v1/organizations/${organizationId}/credentials/${encodeURIComponent(name)}?scope=user`,
    { method: "DELETE" },
  );
}

export async function markCredentialAvailable(
  organizationId: string,
  name: string,
): Promise<OrganizationCredential> {
  return apiFetch<OrganizationCredential>(
    `/v1/organizations/${organizationId}/credentials/${encodeURIComponent(name)}/mark-available`,
    { method: "POST" },
  );
}

export async function setSubscriptionAutoReset(
  organizationId: string,
  name: string,
  enabled: boolean,
): Promise<OrganizationCredential> {
  return apiFetch<OrganizationCredential>(
    `/v1/organizations/${organizationId}/credentials/${encodeURIComponent(name)}/auto-reset`,
    { method: "PUT", body: { enabled } },
  );
}

// An empty label clears the subscription's name.
export async function renameSubscription(
  organizationId: string,
  name: string,
  label: string,
): Promise<OrganizationCredential> {
  return apiFetch<OrganizationCredential>(
    `/v1/organizations/${organizationId}/credentials/${encodeURIComponent(name)}/label`,
    { method: "PUT", body: { label } },
  );
}

// `credentialName` reconnects that subscription; omitted connects another.
export async function startSubscriptionOAuth(
  organizationId: string,
  provider: SubscriptionOAuthProvider,
  credentialName?: string,
): Promise<SubscriptionOAuthStart> {
  return apiFetch<SubscriptionOAuthStart>(
    `/v1/organizations/${organizationId}/credentials/oauth/sessions`,
    {
      method: "POST",
      body: credentialName
        ? { provider, credential_name: credentialName }
        : { provider },
    },
  );
}

export async function completeSubscriptionOAuth(
  organizationId: string,
  sessionToken: string,
  authorizationResponse: string,
): Promise<OrganizationCredential> {
  return apiFetch<OrganizationCredential>(
    `/v1/organizations/${organizationId}/credentials/oauth/sessions/complete`,
    {
      method: "POST",
      body: {
        session_token: sessionToken,
        authorization_response: authorizationResponse,
      },
    },
  );
}

type ApiKeysResponse = {
  api_keys: OrganizationApiKey[];
};

export async function listApiKeys(
  organizationId: string,
): Promise<OrganizationApiKey[]> {
  const resp = await apiFetch<ApiKeysResponse>(
    `/v1/organizations/${organizationId}/api-keys`,
  );
  return resp.api_keys;
}

export async function createApiKey(
  organizationId: string,
  label: string,
  keyType: CreatableOrganizationApiKeyType = "management",
): Promise<IssuedOrganizationApiKey> {
  return apiFetch<IssuedOrganizationApiKey>(
    `/v1/organizations/${organizationId}/api-keys`,
    { method: "POST", body: { label, key_type: keyType } },
  );
}

export async function revokeApiKey(
  organizationId: string,
  apiKeyId: string,
): Promise<OrganizationApiKey> {
  return apiFetch<OrganizationApiKey>(
    `/v1/organizations/${organizationId}/api-keys/${apiKeyId}`,
    { method: "DELETE" },
  );
}

export async function setApiKeyAttribution(
  organizationId: string,
  apiKeyId: string,
  userId: string | null,
): Promise<OrganizationApiKey> {
  return apiFetch<OrganizationApiKey>(
    `/v1/organizations/${organizationId}/api-keys/${apiKeyId}/attribution`,
    { method: "PUT", body: { user_id: userId } },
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
    `/v1/organizations/${organizationId}/routers`,
  );
  return resp.routers;
}

export async function getRouter(
  organizationId: string,
  routerId: string,
): Promise<Router> {
  return apiFetch<Router>(
    `/v1/organizations/${organizationId}/routers/${routerId}`,
  );
}

export async function listRouterRequests(
  organizationId: string,
  routerId: string,
  options: { limit?: number; offset?: number } = {},
): Promise<RouterRequestsPage> {
  const params = new URLSearchParams();
  if (options.limit !== undefined) params.set("limit", String(options.limit));
  if (options.offset !== undefined)
    params.set("offset", String(options.offset));
  const suffix = params.toString() ? `?${params.toString()}` : "";
  return apiFetch<RouterRequestsPage>(
    `/v1/organizations/${organizationId}/routers/${routerId}/requests${suffix}`,
  );
}

export async function listRouterModelCatalog(
  organizationId: string,
  options: { includeDeprecated?: boolean } = {},
): Promise<RouterModelGroup[]> {
  // The API hides deprecated models by default (shared list with the CLI);
  // the frontend keeps opting in so saved routers with a deprecated model
  // enabled still render with full catalog metadata.
  const includeDeprecated = options.includeDeprecated ?? true;
  const suffix = includeDeprecated ? "?include_deprecated=true" : "";
  const resp = await apiFetch<RouterModelCatalogResponse>(
    `/v1/organizations/${organizationId}/routers/model-catalog${suffix}`,
  );
  return resp.groups;
}

export type RouterModelSuggestion = {
  id: string;
  label: string;
  description: string;
  model_ids: string[];
  models: Record<string, ReasoningEffort[]>;
};

type RouterModelSuggestionsResponse = {
  suggestions: RouterModelSuggestion[];
};

export async function listRouterModelSuggestions(
  organizationId: string,
): Promise<RouterModelSuggestion[]> {
  const resp = await apiFetch<RouterModelSuggestionsResponse>(
    `/v1/organizations/${organizationId}/routers/model-suggestions`,
  );
  return resp.suggestions;
}

export type CreateCustomRouterModelInput = {
  id: string;
  provider: string;
  provider_label?: string;
  display_name: string;
  native_model_id: string;
  base_url: string;
  credential_id: string;
  context_window: number;
  supported_thinking_levels?: ReasoningEffort[] | null;
  cost: RouterModelCost;
};

export async function createCustomRouterModel(
  organizationId: string,
  payload: CreateCustomRouterModelInput,
): Promise<RouterModel> {
  return apiFetch<RouterModel>(
    `/v1/organizations/${organizationId}/routers/model-catalog/custom`,
    {
      method: "POST",
      body: payload,
    },
  );
}

export async function deleteCustomRouterModel(
  organizationId: string,
  modelId: string,
): Promise<void> {
  await apiFetch<void>(
    `/v1/organizations/${organizationId}/routers/model-catalog/custom/${encodeURIComponent(modelId)}`,
    { method: "DELETE" },
  );
}

export type CreateRouterInput = {
  name: string;
  enabled_models: string[];
  model_providers?: Record<string, string>;
  provider_keys?: Record<string, string>;
  provider_credential_ids?: Record<string, string>;
  provider_auth?: Record<string, AwsSigV4ProviderAuth>;
  provider_key_sources?: Record<string, ProviderKeySource>;
  routing_strategy?: RoutingStrategy;
  custom_config?: RouterCustomConfig;
  role_models?: RouterRoleModels;
  role_prompts?: RouterRolePrompts;
  model_thinking_levels?: Record<string, ReasoningEffort[]>;
  model_output_token_overrides?: Record<
    string,
    Partial<Record<ReasoningEffort, number>>
  >;
  fast_models?: string[];
  speculative_routing?: boolean;
  session_pinning?: boolean;
  native_compaction?: boolean;
  primary_retries?: number;
  eval_score_imputation?: boolean;
  image_capability_filtering?: boolean;
  allow_long_context?: boolean;
  subscription_providers?: string[];
  subscription_api_fallback_models?: string[];
};

export async function createRouter(
  organizationId: string,
  payload: CreateRouterInput,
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
    model_providers?: Record<string, string>;
    provider_keys?: Record<string, string>;
    provider_credential_ids?: Record<string, string>;
    provider_auth?: Record<string, AwsSigV4ProviderAuth>;
    provider_key_sources?: Record<string, ProviderKeySource>;
    routing_strategy?: RoutingStrategy;
    custom_config?: RouterCustomConfig;
    role_models?: RouterRoleModels;
    role_prompts?: RouterRolePrompts;
    model_thinking_levels?: Record<string, ReasoningEffort[]>;
    model_output_token_overrides?: Record<
      string,
      Partial<Record<ReasoningEffort, number>>
    >;
    fast_models?: string[];
    speculative_routing?: boolean;
    session_pinning?: boolean;
    native_compaction?: boolean;
    primary_retries?: number;
    subscription_providers?: string[];
    subscription_api_fallback_models?: string[];
    eval_score_imputation?: boolean;
    image_capability_filtering?: boolean;
    allow_long_context?: boolean;
  },
): Promise<Router> {
  return apiFetch<Router>(
    `/v1/organizations/${organizationId}/routers/${routerId}`,
    {
      method: "PUT",
      body: payload,
    },
  );
}

export async function setDefaultRouter(
  organizationId: string,
  routerId: string,
): Promise<Router> {
  return apiFetch<Router>(
    `/v1/organizations/${organizationId}/routers/${routerId}/set-default`,
    { method: "POST" },
  );
}

export type CodingAgent =
  | "claude_code"
  | "codex"
  | "muse_code"
  | "opencode"
  | "pi"
  | "openclaw"
  | "hermes";

// Moves a coding agent onto this router, off any router it used before.
export async function assignRouterCodingAgent(
  organizationId: string,
  routerId: string,
  codingAgent: CodingAgent,
): Promise<Router> {
  return apiFetch<Router>(
    `/v1/organizations/${organizationId}/routers/${routerId}/coding-agents/${codingAgent}`,
    { method: "PUT" },
  );
}

export async function deleteRouter(
  organizationId: string,
  routerId: string,
): Promise<Router> {
  return apiFetch<Router>(
    `/v1/organizations/${organizationId}/routers/${routerId}`,
    {
      method: "DELETE",
    },
  );
}

type EvalsResponse = {
  evals: EvalSummary[];
};

export async function listEvals(
  organizationId: string,
): Promise<EvalSummary[]> {
  const resp = await apiFetch<EvalsResponse>(
    `/v1/organizations/${organizationId}/evals`,
  );
  return resp.evals;
}

export async function getEval(
  organizationId: string,
  evalId: string,
): Promise<Eval> {
  return apiFetch<Eval>(`/v1/organizations/${organizationId}/evals/${evalId}`);
}

type EvalMutationPayload = {
  name: string;
  description?: string | null;
  min_score: number;
  max_score: number;
};

export async function createEval(
  organizationId: string,
  payload: EvalMutationPayload & { scores?: EvalScoreInput[] },
): Promise<Eval> {
  return apiFetch<Eval>(`/v1/organizations/${organizationId}/evals`, {
    method: "POST",
    body: payload,
  });
}

export async function updateEval(
  organizationId: string,
  evalId: string,
  payload: EvalMutationPayload,
): Promise<Eval> {
  return apiFetch<Eval>(`/v1/organizations/${organizationId}/evals/${evalId}`, {
    method: "PUT",
    body: payload,
  });
}

export async function deleteEval(
  organizationId: string,
  evalId: string,
): Promise<Eval> {
  return apiFetch<Eval>(`/v1/organizations/${organizationId}/evals/${evalId}`, {
    method: "DELETE",
  });
}

export async function replaceEvalScores(
  organizationId: string,
  evalId: string,
  scores: EvalScoreInput[],
): Promise<Eval> {
  return apiFetch<Eval>(
    `/v1/organizations/${organizationId}/evals/${evalId}/scores`,
    { method: "PUT", body: { scores } },
  );
}

export async function appendEvalScores(
  organizationId: string,
  evalId: string,
  scores: EvalScoreInput[],
): Promise<Eval> {
  return apiFetch<Eval>(
    `/v1/organizations/${organizationId}/evals/${evalId}/scores`,
    { method: "POST", body: { scores } },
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
            : { status: "signed_out" },
        );
        const sub = client.auth.onAuthStateChange((_event, session) => {
          setState(
            session
              ? { status: "signed_in", session }
              : { status: "signed_out" },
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

/** Where the login page at `search` goes once signed in: its `?next=`, or "/". */
export function loginNext(search: string): string {
  return appPath(new URLSearchParams(search).get("next"));
}

/** The login page, going on to `next` once signed in. */
export function loginPath(next: string): string {
  return next === "/" ? "/login" : `/login?${new URLSearchParams({ next })}`;
}

// Where a sign-in under way goes once done. Supabase returns only to the
// callback URL as allow-listed, without a query of ours, and a magic link
// opens it in another tab, so it is kept for every tab as the sign-in starts.
const LOGIN_NEXT_KEY = "dari.loginNext";

export function startLogin(next: string): void {
  window.localStorage.setItem(LOGIN_NEXT_KEY, next);
}

/** Where the sign-in under way goes, read once; "/" for none. */
export function finishLogin(): string {
  const next = window.localStorage.getItem(LOGIN_NEXT_KEY);
  window.localStorage.removeItem(LOGIN_NEXT_KEY);
  return appPath(next);
}

function appPath(path: string | null): string {
  return path?.startsWith("/") && !path.startsWith("//") ? path : "/";
}
