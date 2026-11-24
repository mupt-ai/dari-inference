import { isRecord } from "@mupt-ai/dari-router/policy-engine";
import { HttpError } from "@mupt-ai/dari-gateway/http/errors";
import { SUBSCRIPTION_PLAN_LABELS } from "@mupt-ai/dari-gateway/link/errors";
import { LINK_KEY_PROVIDERS, linkKeyProviderName } from "@mupt-ai/dari-gateway/link/key_providers";
import { type LinkStore, type LinkUsers, linkPlatform } from "@mupt-ai/dari-gateway/link/service";
import type {
  LinkPlanAdded,
  LinkPlatform,
  LinkSubscription,
} from "@mupt-ai/dari-gateway/platform/platform";
import type { SubscriptionKind } from "@mupt-ai/dari-gateway/types";
import { sharedRoutingDb } from "../db/client";
import { linkStore } from "../store/link";
import { internalBackendFetch } from "./internal_backend";

/**
 * Dari Link's storage on hosted Dari: the control plane's Postgres, through
 * the routing service's own role (store/link.ts). A database failure other
 * than a busy pool reads as the failed Link request it was before.
 */
export const hostedLinkStore: LinkStore = storageFailuresAreLinkFailures(linkStore(sharedRoutingDb));

function storageFailuresAreLinkFailures(store: LinkStore): LinkStore {
  return Object.fromEntries(
    Object.entries(store).map(([name, method]) => [
      name,
      async (...args: unknown[]) => {
        try {
          return await (method as (...args: unknown[]) => unknown)(...args);
        } catch (error) {
          if (error instanceof HttpError) throw error;
          throw malformed();
        }
      },
    ]),
  ) as LinkStore;
}

// The Dari web app, where Link users sign in and out.
function webAppUrl(): string {
  const app = process.env.DARI_WEB_APP_URL?.trim().replace(/\/+$/, "");
  if (!app) throw new HttpError(503, "Dari Link is not configured on this deployment.", "link_not_configured");
  return app;
}

/**
 * Link's users on hosted Dari: Dari accounts. A user signs in with Dari (the
 * app's `/link/sign-in` page), so their plans are the ones their account
 * already has, and the pages' cookie remembers them.
 */
export const hostedLinkUsers: LinkUsers = {
  // An app belongs to the organization whose key registers it.
  openRegistration: false,
  sessionSecret() {
    const secret = process.env.DARI_LINK_SESSION_SECRET?.trim();
    if (!secret) throw new HttpError(503, "Dari Link is not configured on this deployment.", "link_not_configured");
    return secret;
  },
  signIn: {
    url: () => `${webAppUrl()}/link/sign-in`,
    signOutUrl: () => `${webAppUrl()}/link/sign-out`,
    async redeem(ticket) {
      const body = await linkCall("/internal/link/sign-in/redeem", { ticket });
      if (body.sign_in === null) return null;
      const signIn = record(body.sign_in);
      return { subject: text(signIn.user_id), state: text(signIn.state), issuedAt: count(signIn.issued_at) };
    },
  },
  connectable: Object.keys(SUBSCRIPTION_PLAN_LABELS) as SubscriptionKind[],
  keyProviders: LINK_KEY_PROVIDERS,
  async registerApp(app, apiKey) {
    await linkCall("/internal/link/apps", {
      client_id: app.clientId,
      name: app.name,
      redirect_uris: app.redirectUris,
      client_secret_hash: app.clientSecretHash,
      api_key: apiKey ?? null,
    });
  },
  async manager(apiKey) {
    return text((await linkCall("/internal/link/manager", { api_key: apiKey })).user_id);
  },
  // Requests are recorded from several instances after they finish, so the
  // hosted platform cannot say when its counts are complete.
  completeThrough: () => null,
  async plans(subject) {
    return list((await linkCall("/internal/link/plans", { user_id: subject })).plans).map(subscriptionFrom);
  },
  async plansWithIds(ids) {
    if (ids.length === 0) return [];
    return list((await linkCall("/internal/link/plans/by-id", { credential_ids: ids })).plans).map(subscriptionFrom);
  },
  async addKey(subject, provider, apiKey) {
    return planAdded(await linkCall("/internal/link/keys", { user_id: subject, provider, api_key: apiKey }));
  },
  async startConnect(kind) {
    const body = await linkCall("/internal/link/connect/start", { kind });
    return { session: text(body.session), authorizationUrl: text(body.authorization_url), userCode: optionalText(body.user_code) };
  },
  async completeConnect(subject, session, authorizationResponse) {
    const body = await linkCall("/internal/link/connect/complete", {
      user_id: subject,
      session,
      authorization_response: authorizationResponse,
    });
    // Null while the provider still waits on the user.
    return body.credential_id === null ? null : planAdded(body);
  },
  async removePlan(subject, credentialId) {
    return (await linkCall("/internal/link/plans/remove", { user_id: subject, credential_id: credentialId })).removed === true;
  },
};

/** Dari Link on hosted Dari: the gateway's rules over the control plane's storage. */
export const hostedLink: LinkPlatform = linkPlatform(hostedLinkStore, hostedLinkUsers);

// The backend answers 401 for a key that cannot act, and 400, 403, or 404 with
// `{"detail": {"code", "message"}}` for a request it refuses.
async function linkCall(path: string, body: Record<string, unknown>): Promise<Record<string, unknown>> {
  try {
    const response = await internalBackendFetch(path, body);
    if (response.status === 204) return {};
    const payload: unknown = await response.json().catch(() => null);
    if (response.ok && isRecord(payload)) return payload;
    const detail = isRecord(payload) && isRecord(payload.detail) ? payload.detail : null;
    if (response.status === 401) throw new HttpError(401, "Missing or invalid Dari API key.", "authentication_error");
    if (
      [400, 403, 404].includes(response.status)
      && typeof detail?.code === "string"
      && typeof detail.message === "string"
    ) {
      throw new HttpError(response.status, detail.message, detail.code);
    }
    throw malformed();
  } catch (error) {
    if (error instanceof HttpError) throw error;
    throw malformed();
  }
}

function planAdded(body: Record<string, unknown>): LinkPlanAdded {
  return { subject: text(body.user_id), credentialId: text(body.credential_id) };
}

// The control plane marks an API key by kind `api_key` and the provider it is
// a key for; the gateway calls its provider `api_key` and names it.
function subscriptionFrom(item: Record<string, unknown>): LinkSubscription {
  const apiKey = item.kind === "api_key";
  return {
    id: text(item.id),
    provider: apiKey ? "api_key" : text(item.provider),
    ...(apiKey ? { apiKeyProvider: text(item.provider) } : {}),
    name: apiKey ? linkKeyProviderName(text(item.provider)) : text(item.name),
    label: optionalText(item.label),
    accountEmail: optionalText(item.account_email),
    unavailableUntil: optionalText(item.unavailable_until),
    usage: list(item.usage ?? []).map((window) => {
      if (typeof window.minutes !== "number" || typeof window.utilization !== "number") throw malformed();
      if (window.model_family != null && window.model_family !== "fable") throw malformed();
      return { ...(window.model_family === "fable" ? { modelFamily: "fable" as const } : {}), minutes: window.minutes, utilization: window.utilization, resetsAt: text(window.resets_at) };
    }),
  };
}

function count(value: unknown): number {
  if (typeof value !== "number") throw malformed();
  return value;
}

function optionalText(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

function record(value: unknown): Record<string, unknown> {
  if (!isRecord(value)) throw malformed();
  return value;
}

function list(value: unknown): Record<string, unknown>[] {
  if (!Array.isArray(value) || !value.every(isRecord)) throw malformed();
  return value;
}

function text(value: unknown): string {
  if (typeof value !== "string") throw malformed();
  return value;
}

function malformed(): HttpError {
  return new HttpError(502, "Dari Link request failed.", "link_backend_failed");
}
