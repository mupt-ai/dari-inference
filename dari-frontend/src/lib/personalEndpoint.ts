import { routingFetch } from "@/lib/api";
import type { LinkDevice, LinkPlan } from "@/lib/linkPlans";

// The user's Dari Link grants: the apps they connected, and personal
// endpoints, grants they make for themselves, called with a key from any app
// that takes the user's own key. The routing service serves them, apart from
// any router.

export type EndpointSpend = {
  credential_id: string;
  // This calendar month (UTC); a plan's is what its requests would have cost
  // at API prices.
  spent_usd: number;
  // The endpoint's requests it served this month, and their tokens.
  requests: number;
  tokens: number;
  // A key's limit.
  monthly_usd: number | null;
  // A plan's limit: the share of its quota past which the endpoint stops
  // using it, and its most-used window now (null when not reported yet).
  max_percent: number | null;
  used_percent: number | null;
  reached: boolean;
  resets_at: string | null;
};

// A plan takes `max_percent`, an API key `monthly_usd`.
export type EndpointLimit = {
  credential_id: string;
  max_percent?: number | null;
  monthly_usd?: number | null;
};

export type PersonalEndpoint = {
  id: string;
  app_name: string;
  endpoint: boolean;
  credential_ids: string[];
  created_at: string;
  limits: EndpointLimit[];
  spend: EndpointSpend[];
};

export type EndpointLimits = EndpointLimit[];

/** The user's grants: connected apps, and endpoints (`endpoint: true`). */
export async function listLinkGrants(): Promise<PersonalEndpoint[]> {
  return (await routingFetch<{ grants: PersonalEndpoint[] }>("/v1/link/grants"))
    .grants;
}

export async function listLinkPlans(): Promise<LinkPlan[]> {
  return (await routingFetch<{ plans: LinkPlan[] }>("/v1/link/plans")).plans;
}

export async function createPersonalEndpoint(input: {
  name: string;
  credential_ids: string[];
  limits: EndpointLimits;
}): Promise<{ grant: PersonalEndpoint; key: string }> {
  return routingFetch("/v1/link/endpoints", { method: "POST", body: input });
}

/** Change a grant's plans and limits; only an endpoint takes a name. */
export async function updateLinkGrant(
  grantId: string,
  input: { name?: string; credential_ids: string[]; limits: EndpointLimits },
): Promise<PersonalEndpoint> {
  const path = `/v1/link/grants/${encodeURIComponent(grantId)}`;
  await routingFetch(path, {
    method: "PUT",
    body: { name: input.name, credential_ids: input.credential_ids },
  });
  await routingFetch(`${path}/limits`, {
    method: "PUT",
    body: { limits: input.limits },
  });
  const updated = (await listLinkGrants()).find((grant) => grant.id === grantId);
  if (!updated) throw new Error("It is gone.");
  return updated;
}

/** Delete an endpoint, or disconnect an app. */
export async function revokeLinkGrant(grantId: string): Promise<void> {
  await routingFetch(`/v1/link/grants/${encodeURIComponent(grantId)}`, {
    method: "DELETE",
  });
}

export async function issuePersonalEndpointKey(
  endpointId: string,
): Promise<string> {
  const { key } = await routingFetch<{ key: string }>(
    `/v1/link/grants/${encodeURIComponent(endpointId)}/keys`,
    { method: "POST" },
  );
  return key;
}

/** A model provider or gateway the user can add an API key for. */
export type LinkKeyProvider = { id: string; name: string };

/** Whose API key the user can add, in the order Link offers them. */
export async function listLinkKeyProviders(): Promise<LinkKeyProvider[]> {
  return (
    await routingFetch<{ key_providers: LinkKeyProvider[] }>("/v1/link/plans")
  ).key_providers;
}

/** Add one of the user's API keys; it comes back as the plans list it. */
export async function addLinkKey(
  provider: string,
  apiKey: string,
): Promise<LinkPlan> {
  return routingFetch("/v1/link/plans", {
    method: "POST",
    body: { provider, api_key: apiKey },
  });
}

export async function removeLinkPlan(planId: string): Promise<void> {
  await routingFetch(`/v1/link/plans/${encodeURIComponent(planId)}`, {
    method: "DELETE",
  });
}

/** The user's computers, which hold their plans. */
export async function listLinkDevices(): Promise<LinkDevice[]> {
  return (await routingFetch<{ devices: LinkDevice[] }>("/v1/link/devices"))
    .devices;
}

/** Name a computer; an empty name goes back to the computer's own. */
export async function renameLinkDevice(
  deviceId: string,
  name: string,
): Promise<LinkDevice> {
  return routingFetch<LinkDevice>(
    `/v1/link/devices/${encodeURIComponent(deviceId)}`,
    { method: "PUT", body: { name } },
  );
}
