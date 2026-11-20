import { routingFetch } from "@/lib/api";
import type { LinkPlan } from "@/lib/linkPlans";

// Personal endpoints are Dari Link grants a user makes for themselves, called
// with a key from any app that takes the user's own key. The routing service
// serves them, apart from any router.

export type EndpointSpend = {
  credential_id: string;
  // This calendar month (UTC); a plan's is what its requests would have cost
  // at API prices.
  spent_usd: number;
  monthly_usd: number | null;
  reached: boolean;
};

export type PersonalEndpoint = {
  id: string;
  app_name: string;
  endpoint: boolean;
  credential_ids: string[];
  created_at: string;
  limits: { credential_id: string; monthly_usd: number }[];
  spend: EndpointSpend[];
};

export type EndpointLimits = { credential_id: string; monthly_usd: number }[];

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
