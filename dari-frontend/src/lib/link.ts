import { apiFetch } from "@/lib/api";
import { ROUTING_URL } from "@/lib/env";

// Where the Dari Link pages take the signed-in user back to: a ticket for
// the state those pages hold in the browser, and the page they came from.
export async function linkSignInUrl(state: string, next: string): Promise<string> {
  const { ticket } = await apiFetch<{ ticket: string }>("/v1/link/sign-in", {
    method: "POST",
    body: { state },
  });
  return `${ROUTING_URL}/v1/link/session?${new URLSearchParams({ ticket, next })}`;
}

// Dari Link apps: the developer side of Connect with Dari. An organization
// registers an app to get the client id its button uses.

export type LinkRegisteredApp = {
  client_id: string;
  name: string;
  redirect_uris: string[];
  confidential: boolean;
  created_at: string;
  // Set once the app is disabled: it takes no new connections and its
  // connections are revoked.
  disabled_at: string | null;
  // Present once, on the response that registers a confidential app or
  // rotates its secret.
  client_secret: string | null;
};

export async function listLinkApps(
  organizationId: string,
): Promise<LinkRegisteredApp[]> {
  const response = await apiFetch<{ apps: LinkRegisteredApp[] }>(
    `/v1/organizations/${organizationId}/link/apps`,
  );
  return response.apps;
}

export async function disableLinkApp(
  organizationId: string,
  clientId: string,
): Promise<void> {
  await apiFetch(
    `/v1/organizations/${organizationId}/link/apps/${encodeURIComponent(clientId)}`,
    { method: "DELETE" },
  );
}

export async function rotateLinkAppSecret(
  organizationId: string,
  clientId: string,
): Promise<LinkRegisteredApp> {
  return apiFetch<LinkRegisteredApp>(
    `/v1/organizations/${organizationId}/link/apps/${encodeURIComponent(clientId)}/secret`,
    { method: "POST" },
  );
}

export async function registerLinkApp(
  organizationId: string,
  payload: { name: string; redirect_uris: string[]; confidential: boolean },
): Promise<LinkRegisteredApp> {
  return apiFetch<LinkRegisteredApp>(
    `/v1/organizations/${organizationId}/link/apps`,
    { method: "POST", body: payload },
  );
}

// One user's live connection to one of the organization's apps. A user is
// named only by their connection (the grant id the app also holds).
export type LinkConnection = {
  grant_id: string;
  client_id: string;
  app_name: string;
  connected_at: string;
  // `kind`: a subscription's, such as `openai_codex`, or `api_key`;
  // `provider`: the subscription's kind, or the provider a key is for.
  plans: { kind: string; provider: string; label: string | null }[];
  requests: number;
  // Input + output + cache read + cache write.
  tokens: number;
  last_used_at: string | null;
};

// The newest connections, and totals over every live one.
export type LinkConnectionsPage = {
  connections: LinkConnection[];
  total: number;
  requests: number;
  tokens: number;
};

export async function listLinkConnections(
  organizationId: string,
): Promise<LinkConnectionsPage> {
  return apiFetch(`/v1/organizations/${organizationId}/link/connections`);
}
