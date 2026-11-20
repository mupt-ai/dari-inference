import { isRecord } from "@mupt-ai/dari-router/policy-engine";
import { HttpError } from "@mupt-ai/dari-gateway/http/errors";
import { type LinkTokenCounts, budgetBody, limitsBody } from "@mupt-ai/dari-gateway/link/budget";
import { SUBSCRIPTION_PLAN_LABELS } from "@mupt-ai/dari-gateway/link/errors";
import type { LinkTokenIssue, LinkTokenKind } from "@mupt-ai/dari-gateway/link/grants";
import { LINK_KEY_PROVIDERS, linkKeyProviderName } from "@mupt-ai/dari-gateway/link/key_providers";
import { type LinkGrantRecord, type LinkStore, type LinkUsers, linkPlatform } from "@mupt-ai/dari-gateway/link/service";
import type {
  LinkApp,
  LinkBudget,
  LinkLimit,
  LinkPlanAdded,
  LinkPlatform,
  LinkSubscription,
} from "@mupt-ai/dari-gateway/platform/platform";
import type { SubscriptionKind } from "@mupt-ai/dari-gateway/types";
import { internalBackendFetch } from "./internal_backend";

/**
 * The control plane as Dari Link's storage: each call is one atomic step over
 * the Link tables, and the rules are the gateway's (link/service.ts). Times
 * cross as epoch milliseconds.
 */
export const hostedLinkStore: LinkStore = {
  async appRecord(clientId) {
    const body = await linkCall("/internal/link/apps/record", { client_id: clientId });
    if (body.app === null) return null;
    const app = record(body.app);
    return { ...appFrom(app), clientSecretHash: optionalText(app.client_secret_hash) };
  },
  async redeemCode({ codeHash, clientId, redirectUri, codeChallenge, tokens, now }) {
    const body = await linkCall("/internal/link/codes/redeem", {
      code_hash: codeHash,
      client_id: clientId,
      redirect_uri: redirectUri,
      code_challenge: codeChallenge,
      tokens: tokens.map(tokenBody),
      now,
    });
    return optionalText(body.grant_id);
  },
  async tokenRecord(tokenHash) {
    const body = await linkCall("/internal/link/tokens/record", { token_hash: tokenHash });
    if (body.token === null) return null;
    const token = record(body.token);
    return {
      kind: text(token.kind) as LinkTokenKind,
      expiresAt: optionalNumber(token.expires_at),
      rotatedAt: optionalNumber(token.rotated_at),
      pins: token.pins === null
        ? null
        : list(token.pins).map((pin) => ({ model: text(pin.model), thinking: optionalText(pin.thinking) })),
      tags: token.tags === null ? null : record(token.tags) as Record<string, string>,
      grantId: text(token.grant_id),
      clientId: text(token.client_id),
      credentialIds: textList(token.credential_ids),
      budget: budgetFrom(token.budget),
      limits: limitsFrom(token.limits),
      revokedAt: optionalNumber(token.revoked_at),
      revokedBy: optionalText(token.revoked_by),
      usable: token.usable === true,
    };
  },
  async issueTokens({ grantId, tokens, rotate, now, forgetBefore }) {
    const body = await linkCall("/internal/link/tokens/issue", {
      grant_id: grantId,
      tokens: tokens.map(tokenBody),
      ...(rotate === undefined ? {} : { rotate }),
      now,
      forget_before: forgetBefore,
    });
    if (body.result !== "ok" && body.result !== "race" && body.result !== "revoked") throw malformed();
    return body.result;
  },
  async deleteToken(tokenHash) {
    await linkCall("/internal/link/tokens/delete", { token_hash: tokenHash });
  },
  async revokeGrant(grantId, by, now) {
    const body = await linkCall("/internal/link/grant/end", { grant_id: grantId, by, now });
    return body.revoked === true;
  },
  async usageRecords(grantId, { since, until, requestId }) {
    const body = await linkCall("/internal/link/grant/usage", {
      grant_id: grantId,
      ...(requestId === undefined ? {} : { request_id: requestId }),
      ...(since === undefined ? {} : { since: since.toISOString() }),
      ...(until === undefined ? {} : { until: until.toISOString() }),
    });
    return list(body.records).map((entry) => ({
      status: optionalText(entry.status),
      model: optionalText(entry.model),
      thinking: optionalText(entry.thinking),
      tags: record(entry.tags) as Record<string, string>,
      ...tokenCounts(entry),
    }));
  },
  async grants(subject) {
    return list((await linkCall("/internal/link/grants/list", { user_id: subject })).grants).map(grantFrom);
  },
  async grant(grantId) {
    const body = await linkCall("/internal/link/grants/get", { grant_id: grantId });
    return body.grant === null ? null : grantFrom(body.grant);
  },
  async saveGrant(request) {
    const body = await linkCall("/internal/link/grants/save", {
      ...(request.grantId === undefined ? {} : { grant_id: request.grantId }),
      user_id: request.subject,
      client_id: request.clientId,
      redirect_uri: request.redirectUri,
      code_hash: request.codeHash,
      code_challenge: request.codeChallenge,
      code_expires_at: request.codeExpiresAt,
      credential_ids: request.credentialIds,
      budget: budgetBody(request.budget),
      now: request.now,
    });
    return optionalText(body.grant_id);
  },
  async createEndpoint(request) {
    const body = await linkCall("/internal/link/grants/create-endpoint", {
      user_id: request.subject,
      name: request.name,
      credential_ids: request.credentialIds,
      limits: limitsBody(request.limits),
      key: tokenBody(request.key),
      now: request.now,
    });
    return text(body.grant_id);
  },
  async updateGrant(grantId, change) {
    const body = await linkCall("/internal/link/grants/update", {
      grant_id: grantId,
      ...(change.credentialIds === undefined ? {} : { credential_ids: change.credentialIds }),
      ...(change.budget === undefined ? {} : { budget: budgetBody(change.budget) }),
      ...(change.limits === undefined ? {} : { limits: limitsBody(change.limits) }),
      ...(change.name === undefined ? {} : { name: change.name }),
    });
    return body.updated === true;
  },
  async budgetUses(grantId, since) {
    const body = await linkCall("/internal/link/grants/budget-uses", { grant_id: grantId, since });
    return list(body.uses).map((use) => ({
      at: new Date(count(use.at)),
      ...tokenCounts(use),
      costUsd: typeof use.cost_usd === "number" ? use.cost_usd : 0,
      credentialId: optionalText(use.credential_id),
    }));
  },
};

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

function tokenBody(token: LinkTokenIssue) {
  return {
    token_hash: token.tokenHash,
    kind: token.kind,
    expires_at: token.expiresAt,
    ...(token.pins === undefined ? {} : { pins: token.pins }),
    ...(token.tags === undefined ? {} : { tags: token.tags }),
  };
}

function appFrom(value: unknown): LinkApp {
  const app = record(value);
  return {
    clientId: text(app.client_id),
    name: text(app.name),
    redirectUris: textList(app.redirect_uris),
    confidential: app.confidential === true,
  };
}

function grantFrom(value: unknown): LinkGrantRecord {
  const grant = record(value);
  return {
    id: text(grant.id),
    clientId: text(grant.client_id),
    appName: text(grant.app_name),
    subject: optionalText(grant.user_id),
    credentialIds: textList(grant.credential_ids),
    createdAt: text(grant.created_at),
    budget: budgetFrom(grant.budget),
    limits: limitsFrom(grant.limits),
  };
}

function limitsFrom(value: unknown): LinkLimit[] {
  return list(value ?? []).map((entry) => {
    if (typeof entry.monthly_usd !== "number") throw malformed();
    return { credentialId: text(entry.credential_id), monthlyUsd: entry.monthly_usd };
  });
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

function tokenCounts(entry: Record<string, unknown>): LinkTokenCounts {
  return {
    inputTokens: count(entry.input_tokens),
    outputTokens: count(entry.output_tokens),
    cacheReadTokens: count(entry.cache_read_tokens),
    cacheWriteTokens: count(entry.cache_write_tokens),
  };
}

function budgetFrom(value: unknown): LinkBudget[] {
  return list(value ?? []).map((entry) => {
    if (typeof entry.window_minutes !== "number" || typeof entry.max_tokens !== "number") throw malformed();
    return { windowMinutes: entry.window_minutes, maxTokens: entry.max_tokens };
  });
}

function count(value: unknown): number {
  if (typeof value !== "number") throw malformed();
  return value;
}

function optionalNumber(value: unknown): number | null {
  return typeof value === "number" ? value : null;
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

function textList(value: unknown): string[] {
  if (!Array.isArray(value) || !value.every((item) => typeof item === "string")) throw malformed();
  return value;
}

function text(value: unknown): string {
  if (typeof value !== "string") throw malformed();
  return value;
}

function malformed(): HttpError {
  return new HttpError(502, "Dari Link request failed.", "link_backend_failed");
}
