import { routingFetch } from "@/lib/api";
import type { LinkDevice, LinkPlan } from "@/lib/linkPlans";

// Personal endpoints are Dari Link grants a user makes for themselves, called
// with a key from any app that takes the user's own key. The routing service
// serves them, apart from any router.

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

export async function listPersonalEndpoints(): Promise<PersonalEndpoint[]> {
  const { grants } = await routingFetch<{ grants: PersonalEndpoint[] }>(
    "/v1/link/grants",
  );
  return grants.filter((grant) => grant.endpoint);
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

export async function updatePersonalEndpoint(
  endpointId: string,
  input: { name: string; credential_ids: string[]; limits: EndpointLimits },
): Promise<PersonalEndpoint> {
  const path = `/v1/link/grants/${encodeURIComponent(endpointId)}`;
  await routingFetch(path, {
    method: "PUT",
    body: { name: input.name, credential_ids: input.credential_ids },
  });
  await routingFetch(`${path}/limits`, {
    method: "PUT",
    body: { limits: input.limits },
  });
  const updated = (await listPersonalEndpoints()).find(
    (endpoint) => endpoint.id === endpointId,
  );
  if (!updated) throw new Error("The endpoint is gone.");
  return updated;
}

export async function deletePersonalEndpoint(endpointId: string): Promise<void> {
  await routingFetch(`/v1/link/grants/${encodeURIComponent(endpointId)}`, {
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
