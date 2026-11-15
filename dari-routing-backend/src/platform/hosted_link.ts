import { isRecord } from "@mupt-ai/dari-router/policy-engine";
import { HttpError } from "@mupt-ai/dari-gateway/http/errors";
import { LINK_TOKEN_ERROR_CODES, linkGrantRevoked, linkTokenExpired } from "@mupt-ai/dari-gateway/models/link_errors";
import type {
  LinkApp,
  LinkBudget,
  LinkClient,
  LinkPlatform,
  LinkSubscription,
  LinkTokens,
  LinkUsageTotals,
} from "@mupt-ai/dari-gateway/platform/platform";
import { internalBackendFetch } from "./internal_backend";

/**
 * Dari Link on the control plane: apps, grants, and tokens live in the
 * backend, which authenticates the user's management key and the app's
 * client secret. Users approve grants on the Dari app's consent page. Link tokens resolve through the ordinary router resolve. An
 * app registered without a key (RFC 7591) has no owner.
 */
export const hostedLink: LinkPlatform = {
  // Users approve on the Dari app, signed in to it; DARI_APP_URL points a
  // deployment at its own app.
  get approval() {
    const appUrl = process.env.DARI_APP_URL?.trim().replace(/\/+$/, "") || "https://app.dari.dev";
    return {
      consentUrl: `${appUrl}/link/authorize`,
      connectedAppsUrl: `${appUrl}/credentials?section=connected-apps`,
    };
  },
  async registerApp({ apiKey, name, redirectUris, confidential }) {
    const body = await linkCall("/internal/link/apps", {
      ...(apiKey === undefined ? {} : { api_key: apiKey }),
      name,
      redirect_uris: redirectUris,
      confidential: confidential === true,
    });
    return {
      ...appFrom(body),
      ...(typeof body.client_secret === "string" ? { clientSecret: body.client_secret } : {}),
    };
  },
  async app(clientId) {
    const body = await linkCall("/internal/link/apps/lookup", { client_id: clientId });
    return body.app === null ? null : appFrom(body.app);
  },
  async exchangeCode(request) {
    return tokensFrom(await linkCall("/internal/link/token/code", {
      ...clientFrom(request),
      code: request.code,
      redirect_uri: request.redirectUri,
      code_challenge: request.codeChallenge,
    }));
  },
  async refresh(request) {
    return tokensFrom(await linkCall("/internal/link/token/refresh", {
      ...clientFrom(request),
      refresh_token: request.refreshToken,
    }));
  },
  async exchangeToken(request) {
    const body = await linkCall("/internal/link/token/exchange", {
      ...clientFrom(request),
      subject_token: request.subjectToken,
      models: request.models.map((entry) => ({ model: entry.model, thinking: entry.thinking ?? null })),
      expires_in: request.expiresIn,
      tags: request.tags,
    });
    if (typeof body.expires_in !== "number") throw malformed();
    return { accessToken: text(body.access_token), expiresIn: body.expires_in, grantId: text(body.grant_id) };
  },
  async grant(accessToken) {
    const body = await linkCall("/internal/link/grant", { access_token: accessToken });
    if (body.grant === null) {
      throw new HttpError(401, "Missing or invalid Dari Link access token.", "authentication_error");
    }
    const grant = record(body.grant);
    return {
      id: text(grant.id),
      clientId: text(grant.client_id),
      appName: text(grant.app_name),
      createdAt: text(grant.created_at),
      subscriptions: list(grant.subscriptions).map(subscriptionFrom),
      budget: budgetFrom(grant.budget),
      user: userFrom(grant.user),
    };
  },
  async usage({ accessToken, tags, since, until, groupByTag, requestId }) {
    const body = await linkCall("/internal/link/usage", {
      access_token: accessToken,
      tags,
      ...(requestId === undefined ? {} : { request_id: requestId }),
      ...(since === undefined ? {} : { since: since.toISOString() }),
      ...(until === undefined ? {} : { until: until.toISOString() }),
      ...(groupByTag === undefined ? {} : { group_by_tag: groupByTag }),
    });
    if (body.usage === null) {
      throw new HttpError(401, "Missing or invalid Dari Link access token.", "authentication_error");
    }
    const usage = record(body.usage);
    return {
      ...usageTotalsFrom(usage),
      byModel: list(usage.by_model).map((entry) => ({
        model: text(entry.model),
        thinking: optionalText(entry.thinking),
        ...usageTotalsFrom(entry),
      })),
      ...(usage.by_tag === undefined || usage.by_tag === null
        ? {}
        : {
            byTag: list(usage.by_tag).map((entry) => ({ value: optionalText(entry.value), ...usageTotalsFrom(entry) })),
          }),
      // Requests are recorded from several instances after they finish, so
      // the hosted platform cannot say when its counts are complete.
      completeThrough: null,
    };
  },
  async revokeToken(request) {
    await linkCall("/internal/link/revoke", { ...clientFrom(request), token: request.token });
  },
  async grants(apiKey) {
    const body = await linkCall("/internal/link/grants", { api_key: apiKey });
    return list(body.grants).map((item) => ({
      id: text(item.id),
      clientId: text(item.client_id),
      appName: text(item.app_name),
      credentialIds: list(item.credential_ids, (id): id is string => typeof id === "string"),
      createdAt: text(item.created_at),
      budget: budgetFrom(item.budget),
    }));
  },
  async setBudget({ apiKey, grantId, budget }) {
    const body = await linkCall("/internal/link/grants/budget", {
      api_key: apiKey,
      grant_id: grantId,
      budget: budgetBody(budget),
    });
    return body.updated === true;
  },
  async revokeGrant({ apiKey, grantId }) {
    const body = await linkCall("/internal/link/grants/revoke", { api_key: apiKey, grant_id: grantId });
    return body.revoked === true;
  },
};

/**
 * The 401 a dead link token gets, from the control plane's detail: why, and
 * for a revoked grant who ended it and when. Null for any other 401.
 */
export function linkTokenError(detail: unknown): HttpError | null {
  if (
    !isRecord(detail)
    || typeof detail.code !== "string"
    || typeof detail.message !== "string"
    || !(LINK_TOKEN_ERROR_CODES as readonly string[]).includes(detail.code)
  ) {
    return null;
  }
  return detail.code === "grant_revoked"
    ? linkGrantRevoked(optionalText(detail.revoked_by), optionalText(detail.revoked_at))
    : linkTokenExpired();
}

// The backend answers 401 for a key that cannot act (with a detail naming why
// for a dead link token), and 400, 403, or 404 with
// `{"detail": {"code", "message"}}` for a request it refuses. A confidential
// client without its secret is `invalid_client`, a 401 at the token endpoint.
async function linkCall(path: string, body: Record<string, unknown>): Promise<Record<string, unknown>> {
  try {
    const response = await internalBackendFetch(path, body);
    const payload: unknown = await response.json().catch(() => null);
    if (response.ok && isRecord(payload)) return payload;
    const detail = isRecord(payload) && isRecord(payload.detail) ? payload.detail : null;
    if (response.status === 401) {
      throw linkTokenError(detail) ?? new HttpError(401, "Missing or invalid Dari API key.", "authentication_error");
    }
    if (
      [400, 403, 404].includes(response.status)
      && typeof detail?.code === "string"
      && typeof detail.message === "string"
    ) {
      throw new HttpError(detail.code === "invalid_client" ? 401 : response.status, detail.message, detail.code);
    }
    throw malformed();
  } catch (error) {
    if (error instanceof HttpError) throw error;
    throw new HttpError(502, "Dari Link request failed.", "link_backend_failed");
  }
}

function clientFrom(client: LinkClient): { client_id: string; client_secret?: string } {
  return { client_id: client.clientId, ...(client.clientSecret ? { client_secret: client.clientSecret } : {}) };
}

function appFrom(value: unknown): LinkApp {
  const app = record(value);
  return {
    clientId: text(app.client_id),
    name: text(app.name),
    redirectUris: list(app.redirect_uris, (uri): uri is string => typeof uri === "string"),
    confidential: app.confidential === true,
  };
}

// The control plane names an API key by kind `api_key`, the provider it is a
// key for, and that provider's name; the gateway calls its provider `api_key`
// and shows its name.
function subscriptionFrom(item: Record<string, unknown>): LinkSubscription {
  const apiKey = item.kind === "api_key";
  return {
    id: text(item.id),
    provider: apiKey ? "api_key" : text(item.provider),
    ...(apiKey ? { apiKeyProvider: text(item.provider) } : {}),
    name: text(apiKey ? item.title : item.name),
    label: optionalText(item.label),
    accountEmail: optionalText(item.account_email),
    unavailableUntil: optionalText(item.unavailable_until),
    usage: list(item.usage ?? []).map((window) => {
      if (typeof window.minutes !== "number" || typeof window.utilization !== "number") throw malformed();
      return { minutes: window.minutes, utilization: window.utilization, resetsAt: text(window.resets_at) };
    }),
    budget: list(item.budget ?? []).map((standing) => {
      if (
        typeof standing.window_minutes !== "number"
        || typeof standing.max_share !== "number"
        || typeof standing.used_share !== "number"
      ) {
        throw malformed();
      }
      return {
        windowMinutes: standing.window_minutes,
        maxShare: standing.max_share,
        usedShare: standing.used_share,
        resetsAt: optionalText(standing.resets_at),
      };
    }),
  };
}

function userFrom(value: unknown): { email: string | null; name: string | null } | null {
  if (value === undefined || value === null) return null;
  const user = record(value);
  return { email: optionalText(user.email), name: optionalText(user.name) };
}

function budgetBody(budget: readonly LinkBudget[]) {
  return budget.map((entry) => ({ window_minutes: entry.windowMinutes, max_share: entry.maxShare }));
}

function budgetFrom(value: unknown): LinkBudget[] {
  return list(value ?? []).map((entry) => {
    if (typeof entry.window_minutes !== "number" || typeof entry.max_share !== "number") throw malformed();
    return { windowMinutes: entry.window_minutes, maxShare: entry.max_share };
  });
}

function usageTotalsFrom(value: Record<string, unknown>): LinkUsageTotals {
  const count = (field: unknown) => {
    if (typeof field !== "number") throw malformed();
    return field;
  };
  return {
    requests: count(value.requests),
    errors: count(value.errors),
    inputTokens: count(value.input_tokens),
    outputTokens: count(value.output_tokens),
    cacheReadTokens: count(value.cache_read_tokens),
    cacheWriteTokens: count(value.cache_write_tokens),
  };
}

function optionalText(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

function tokensFrom(body: Record<string, unknown>): LinkTokens {
  if (typeof body.expires_in !== "number") throw malformed();
  return { accessToken: text(body.access_token), refreshToken: text(body.refresh_token), expiresIn: body.expires_in };
}

function record(value: unknown): Record<string, unknown> {
  if (!isRecord(value)) throw malformed();
  return value;
}

function list<T = Record<string, unknown>>(
  value: unknown,
  item: (entry: unknown) => entry is T = isRecord as (entry: unknown) => entry is T,
): T[] {
  if (!Array.isArray(value) || !value.every(item)) throw malformed();
  return value;
}

function text(value: unknown): string {
  if (typeof value !== "string") throw malformed();
  return value;
}

function malformed(): HttpError {
  return new HttpError(502, "Dari Link request failed.", "link_backend_failed");
}
