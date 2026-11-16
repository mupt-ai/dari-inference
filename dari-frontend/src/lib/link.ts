import { apiFetch } from "@/lib/api";
import type {
  SubscriptionOAuthProvider,
  SubscriptionUsageWindow,
} from "@/lib/auth";

// Dari Link: an app asks to use the signed-in user's subscriptions. The
// routing gateway validates the app's authorization request and sends the
// user to /link/authorize with it; approving returns a one-time code to the app.

export type LinkPlanAudience = "any_app" | "claude_code" | "muse_code";

// The most tokens an app may use per rolling window, across its whole grant.
export type LinkBudgetEntry = { window_minutes: number; max_tokens: number };

// A budget window as it stands: the tokens the app used in it, and, at the
// cap, when enough rolls off to serve again.
export type LinkBudgetStanding = LinkBudgetEntry & {
  used_tokens: number;
  resets_at: string | null;
};

// One of the user's subscriptions or Link API keys, as the consent page
// lists it. `provider` is the plan kind for a subscription, or the key's
// provider (`openrouter`) for an API key.
export type LinkConsentPlan = {
  id: string;
  kind: SubscriptionOAuthProvider | "api_key";
  title: string;
  provider: string;
  name: string;
  label: string | null;
  account_email: string | null;
  unavailable_until: string | null;
  usage: SubscriptionUsageWindow[];
  // Who the plan serves: any app, or only an app that runs that client.
  serves: LinkPlanAudience;
  // False when the plan serves only a client the app does not run.
  usable: boolean;
};

export type LinkKeyProvider = { id: string; name: string };

export type LinkConsent = {
  app: { client_id: string; name: string; redirect_host: string };
  plans: LinkConsentPlan[];
  // Subscription kinds the user may connect now, and providers they may add
  // an API key for: what the app asked for that it can use.
  connectable: SubscriptionOAuthProvider[];
  key_providers: LinkKeyProvider[];
  // Update mode: the grant being changed, as it stands.
  grant: {
    id: string;
    credential_ids: string[];
    budget: LinkBudgetEntry[];
    save_history: boolean;
  } | null;
};

export type LinkUsageTotals = {
  requests: number;
  errors: number;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
};

export type LinkConnectedApp = {
  id: string;
  client_id: string;
  app_name: string;
  credential_ids: string[];
  created_at: string;
  budget: LinkBudgetStanding[];
  // Whether the app's conversations are stored and shown in Activity.
  save_history: boolean;
  plans: Array<{
    id: string;
    kind: SubscriptionOAuthProvider | "api_key";
    title: string;
    provider: string;
    label: string | null;
    account_email: string | null;
  }>;
  usage: LinkUsageTotals;
};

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

// How each kind of plan reads, and whose sign-in connects it.
export const LINK_KINDS: Record<
  SubscriptionOAuthProvider,
  { name: string; plan: string; at: string }
> = {
  anthropic_claude_code: { name: "Claude", plan: "Pro, Max or Ultra plan", at: "Claude" },
  openai_codex: { name: "ChatGPT", plan: "Plus or Pro plan", at: "OpenAI" },
  meta_muse: { name: "Meta Muse", plan: "Muse Code plan", at: "Meta" },
  opencode_go: { name: "OpenCode Go", plan: "Go plan", at: "OpenCode" },
};

// The rolling windows a budget can cap.
export const LINK_BUDGET_WINDOWS = [
  { minutes: 5 * 60, label: "Per 5 Hours", span: "in 5 hours" },
  { minutes: 7 * 24 * 60, label: "Per Week", span: "this week" },
] as const;

export type LinkAuthorizeRequest = {
  clientId: string;
  redirectUri: string;
  state: string | null;
  codeChallenge: string;
  // Post the result to the window that opened this page instead of redirecting.
  webMessage: boolean;
  // The clients the app runs, the plan kinds it asked to connect, and the
  // providers whose API keys it takes.
  clients: string[];
  plans: string[];
  keyProviders: string[];
  purposes: Partial<Record<LinkPlanAudience, string>>;
  // Update mode: the user's grant for the app whose plans change in place.
  grantId: string | null;
};

const CHALLENGE = /^[A-Za-z0-9_-]{43}$/;
const AUDIENCES: LinkPlanAudience[] = ["any_app", "claude_code", "muse_code"];
const MAX_PURPOSE_CHARS = 200;

function listParam(value: string | null): string[] {
  return [...new Set((value ?? "").split(/[\s,]+/).filter(Boolean))];
}

// The authorization request in the page's query, or null when it is not one
// the gateway would have sent.
export function parseLinkAuthorizeRequest(
  params: URLSearchParams,
): LinkAuthorizeRequest | null {
  const clientId = params.get("client_id") ?? "";
  const redirectUri = params.get("redirect_uri") ?? "";
  const codeChallenge = params.get("code_challenge") ?? "";
  if (
    !clientId ||
    !redirectUri ||
    params.get("response_type") !== "code" ||
    params.get("code_challenge_method") !== "S256" ||
    !CHALLENGE.test(codeChallenge)
  ) {
    return null;
  }
  try {
    new URL(redirectUri);
  } catch {
    return null;
  }
  const purposes: LinkAuthorizeRequest["purposes"] = {};
  for (const audience of AUDIENCES) {
    const purpose = params.get(`purpose_${audience}`)?.trim();
    if (purpose) purposes[audience] = purpose.slice(0, MAX_PURPOSE_CHARS);
  }
  return {
    clientId,
    redirectUri,
    state: params.get("state"),
    codeChallenge,
    webMessage: params.get("response_mode") === "web_message",
    clients: listParam(params.get("client")),
    plans: listParam(params.get("plans")),
    keyProviders: listParam(params.get("key_providers")),
    purposes,
    grantId: params.get("grant_id"),
  };
}

// The approval step the user reached, which the popup tells the app that
// opened it, so the app knows where a user who leaves left. Posted only once
// Dari accepted the request, so an unknown app learns nothing.
export type LinkStep = "connect_subscription" | "choose_plans";

// Tell the opening app which step the user reached, addressed to the app's
// own origin. Nothing when the page is not a popup an app opened.
export function postLinkStep(
  request: LinkAuthorizeRequest,
  step: LinkStep,
  opener: Window | null = window.opener as Window | null,
): void {
  if (!request.webMessage || !opener) return;
  // Steps are their own message type, so an app that waits for the result
  // ("dari-link") never mistakes one for it.
  opener.postMessage(
    {
      type: "dari-link-event",
      version: "1",
      event: step,
      ...(request.state !== null ? { state: request.state } : {}),
    },
    new URL(request.redirectUri).origin,
  );
}

export type LinkResult =
  { code: string } | { error: string; error_description?: string };

// Where the result goes: a message for the opener, addressed to the app's own
// origin, or the app's redirect URI with the result in its query.
export function linkReturn(
  request: LinkAuthorizeRequest,
  result: LinkResult,
  hasOpener: boolean,
):
  | { kind: "message"; message: Record<string, string>; targetOrigin: string }
  | { kind: "redirect"; url: string } {
  const fields: Record<string, string> = {
    ...result,
    ...(request.state !== null ? { state: request.state } : {}),
  };
  if (request.webMessage && hasOpener) {
    return {
      kind: "message",
      message: { type: "dari-link", ...fields },
      targetOrigin: new URL(request.redirectUri).origin,
    };
  }
  const url = new URL(request.redirectUri);
  for (const [name, value] of Object.entries(fields)) {
    url.searchParams.set(name, value);
  }
  return { kind: "redirect", url: url.toString() };
}

// A token count the way people write it: 500K, 1.5M, 2000.
export function formatTokenCount(tokens: number): string {
  for (const [size, unit] of [
    [1e9, "B"],
    [1e6, "M"],
    [1e3, "K"],
  ] as const) {
    if (tokens >= size) {
      return `${Number((tokens / size).toFixed(tokens >= size * 100 ? 0 : 1))}${unit}`;
    }
  }
  return String(tokens);
}

// A typed token count: a whole number, optionally with K, M or B (500K,
// 1.5M). Null when it is not one, or not above zero.
export function parseTokenCount(value: string): number | null {
  const match = /^(\d+(?:\.\d+)?)\s*([kmb])?$/i.exec(value.trim().replaceAll(",", ""));
  if (match === null) return null;
  const scale = { k: 1e3, m: 1e6, b: 1e9 }[
    (match[2] ?? "").toLowerCase() as "k" | "m" | "b"
  ] ?? 1;
  const tokens = Math.round(Number(match[1]) * scale);
  return tokens > 0 ? tokens : null;
}

// Token fields to a budget: blank is no limit for that window. Null when a
// field is not a token count.
export function linkBudgetFromFields(
  fields: Record<number, string>,
): LinkBudgetEntry[] | null {
  const budget: LinkBudgetEntry[] = [];
  for (const window of LINK_BUDGET_WINDOWS) {
    const value = (fields[window.minutes] ?? "").trim();
    if (value === "") continue;
    const tokens = parseTokenCount(value);
    if (tokens === null) return null;
    budget.push({ window_minutes: window.minutes, max_tokens: tokens });
  }
  return budget;
}

export function linkBudgetFields(
  budget: LinkBudgetEntry[],
): Record<number, string> {
  return Object.fromEntries(
    // The exact count: a compact one ("1.3M") would change the cap on save.
    budget.map((entry) => [entry.window_minutes, entry.max_tokens.toLocaleString("en-US")]),
  );
}

const ONLY_CLIENT_NAMES = { claude_code: "Claude Code", muse_code: "Muse Code" };

// What a plan's row says under its name: the account, how much of its quota
// is used, and why the app cannot use it or what the app says it is for.
export function linkPlanNotes(
  plan: LinkConsentPlan,
  appName: string,
  purposes: LinkAuthorizeRequest["purposes"],
  now: number = Date.now(),
): string[] {
  const account = plan.label ?? plan.account_email;
  if (plan.kind === "api_key") return ["API key", ...(account ? [account] : [])];
  const notes = account ? [account] : [];
  const used = plan.usage.reduce((most, window) => Math.max(most, window.utilization), -1);
  if (plan.unavailable_until && Date.parse(plan.unavailable_until) > now) {
    notes.push("At its usage limit");
  } else if (used >= 0) {
    notes.push(`${Math.round(used * 100)}% of its quota used`);
  }
  if (!plan.usable && plan.serves !== "any_app") {
    notes.push(`Only ${ONLY_CLIENT_NAMES[plan.serves]} can use it, so ${appName} cannot`);
  } else {
    const purpose = purposes[plan.serves]?.replace(/[.\s]+$/, "");
    if (purpose) notes.push(`${appName} says: ${purpose}`);
  }
  return notes;
}

// What the share step starts with: a new connection ticks every plan the app
// can use, so approving is one click; an update starts from what the grant
// shares now. History stays off unless the grant saves it.
export function linkInitialChoice(consent: LinkConsent): {
  selected: Set<string>;
  saveHistory: boolean;
} {
  if (consent.grant) {
    return {
      selected: new Set(consent.grant.credential_ids),
      saveHistory: consent.grant.save_history,
    };
  }
  return {
    selected: new Set(consent.plans.filter((plan) => plan.usable).map((plan) => plan.id)),
    saveHistory: false,
  };
}

// Someone with a plan the app can use, or changing a grant, goes straight to
// sharing; anyone else starts with what connecting means.
export function linkStartsAtShare(consent: LinkConsent): boolean {
  return consent.grant !== null || consent.plans.some((plan) => plan.usable);
}

export async function getLinkConsent(
  organizationId: string,
  request: LinkAuthorizeRequest,
): Promise<LinkConsent> {
  const query = new URLSearchParams({
    client_id: request.clientId,
    redirect_uri: request.redirectUri,
    ...(request.clients.length > 0 ? { client: request.clients.join(" ") } : {}),
    ...(request.plans.length > 0 ? { plans: request.plans.join(" ") } : {}),
    ...(request.keyProviders.length > 0
      ? { key_providers: request.keyProviders.join(" ") }
      : {}),
    ...(request.grantId !== null ? { grant_id: request.grantId } : {}),
  });
  return apiFetch<LinkConsent>(
    `/v1/organizations/${organizationId}/link/consent?${query}`,
  );
}

export async function approveLinkConsent(
  organizationId: string,
  request: LinkAuthorizeRequest,
  choice: {
    credentialIds: string[];
    budget: LinkBudgetEntry[];
    saveHistory: boolean;
  },
): Promise<string> {
  const response = await apiFetch<{ code: string }>(
    `/v1/organizations/${organizationId}/link/consent`,
    {
      method: "POST",
      body: {
        client_id: request.clientId,
        redirect_uri: request.redirectUri,
        code_challenge: request.codeChallenge,
        credential_ids: choice.credentialIds,
        budget: choice.budget,
        clients: request.clients,
        plans: request.plans,
        key_providers: request.keyProviders,
        save_history: choice.saveHistory,
        ...(request.grantId !== null ? { grant_id: request.grantId } : {}),
      },
    },
  );
  return response.code;
}

// Stores the user's API key for a provider, once the provider accepts it.
export async function addLinkKey(
  organizationId: string,
  provider: string,
  apiKey: string,
): Promise<LinkConsentPlan> {
  return apiFetch<LinkConsentPlan>(
    `/v1/organizations/${organizationId}/link/keys`,
    { method: "POST", body: { provider, api_key: apiKey } },
  );
}

// Deletes one of the user's subscriptions or Link API keys; every app that
// shared it stops using it.
export async function removeLinkPlan(
  organizationId: string,
  credentialId: string,
): Promise<void> {
  await apiFetch(
    `/v1/organizations/${organizationId}/link/plans/${encodeURIComponent(credentialId)}`,
    { method: "DELETE" },
  );
}

export async function listLinkGrants(
  organizationId: string,
): Promise<LinkConnectedApp[]> {
  const response = await apiFetch<{ grants: LinkConnectedApp[] }>(
    `/v1/organizations/${organizationId}/link/grants`,
  );
  return response.grants;
}

export async function revokeLinkGrant(
  organizationId: string,
  grantId: string,
): Promise<void> {
  await apiFetch(
    `/v1/organizations/${organizationId}/link/grants/${encodeURIComponent(grantId)}`,
    { method: "DELETE" },
  );
}

export async function setLinkGrantBudget(
  organizationId: string,
  grantId: string,
  budget: LinkBudgetEntry[],
): Promise<void> {
  await apiFetch(
    `/v1/organizations/${organizationId}/link/grants/${encodeURIComponent(grantId)}/budget`,
    { method: "PUT", body: { budget } },
  );
}

export async function setLinkGrantHistory(
  organizationId: string,
  grantId: string,
  saveHistory: boolean,
): Promise<void> {
  await apiFetch(
    `/v1/organizations/${organizationId}/link/grants/${encodeURIComponent(grantId)}/history`,
    { method: "PUT", body: { save_history: saveHistory } },
  );
}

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
