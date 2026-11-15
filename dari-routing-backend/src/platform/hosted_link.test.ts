import { afterEach, beforeEach, expect, test } from "bun:test";
import { HttpError } from "@mupt-ai/dari-gateway/http/errors";

import { handleLinkRequest } from "@mupt-ai/dari-gateway/ingress/link";
import type { GatewayPlatform, SubscriptionHold } from "@mupt-ai/dari-gateway/platform/platform";

import { hostedLink } from "./hosted_link";
import { markSubscriptionUnavailable, resolveRouter } from "./hosted_platform";

const originalFetch = globalThis.fetch;

beforeEach(() => {
  process.env.DARI_BACKEND_INTERNAL_URL = "http://backend.test";
  process.env.DARI_ROUTING_INTERNAL_TOKEN = "internal-token";
});

afterEach(() => {
  delete process.env.DARI_BACKEND_INTERNAL_URL;
  delete process.env.DARI_ROUTING_INTERNAL_TOKEN;
  globalThis.fetch = originalFetch;
});

function answer(status: number, body: unknown, calls: Array<{ url: string; body: unknown }> = []) {
  globalThis.fetch = (async (url: string, init: RequestInit) => {
    calls.push({ url, body: JSON.parse(String(init.body)) });
    return Response.json(body, { status });
  }) as unknown as typeof fetch;
  return calls;
}

async function failure(promise: Promise<unknown>): Promise<HttpError> {
  try {
    await promise;
  } catch (error) {
    if (error instanceof HttpError) return error;
    throw error;
  }
  throw new Error("expected a failure");
}

test("a code exchange reaches the control plane and returns its tokens", async () => {
  const calls = answer(200, { access_token: "dlk_at_1", refresh_token: "dlk_rt_1", expires_in: 3600 });
  const tokens = await hostedLink.exchangeCode({
    clientId: "lnk_1",
    code: "dlk_code_1",
    redirectUri: "https://app.example/cb",
    codeChallenge: "challenge",
  });
  expect(tokens).toEqual({ accessToken: "dlk_at_1", refreshToken: "dlk_rt_1", expiresIn: 3600 });
  expect(calls).toEqual([{
    url: "http://backend.test/internal/link/token/code",
    body: { client_id: "lnk_1", code: "dlk_code_1", redirect_uri: "https://app.example/cb", code_challenge: "challenge" },
  }]);
});

test("control-plane refusals keep their status and code; anything else is a 502", async () => {
  answer(400, { detail: { code: "invalid_grant", message: "The refresh token is invalid or revoked." } });
  expect(await failure(hostedLink.refresh({ clientId: "lnk_1", refreshToken: "dlk_rt_old" }))).toMatchObject({
    status: 400,
    code: "invalid_grant",
  });
  answer(401, { detail: "Invalid key." });
  expect((await failure(hostedLink.grants("dari_x"))).status).toBe(401);
  answer(500, { detail: "boom" });
  expect((await failure(hostedLink.grants("dari_x"))).status).toBe(502);
  answer(200, { grants: [{ id: 1 }] });
  expect((await failure(hostedLink.grants("dari_x"))).status).toBe(502);
});

test("an unknown client id is null", async () => {
  answer(200, { app: null });
  expect(await hostedLink.app("lnk_missing")).toBeNull();
});

test("a hold under a Link grant asks the control plane about the grant's plans only", async () => {
  const calls = answer(200, { updated: true, next_available: false });
  const next = await markSubscriptionUnavailable({
    userId: "user_1",
    credentialId: "cred_a",
    linkGrantId: "lgr_1",
    limit: { oauthProvider: "anthropic_claude_code", resetsAt: new Date("2026-11-14T00:00:00Z"), reason: "limit" },
  } as SubscriptionHold);
  expect(next).toBe(false);
  expect(calls[0]).toEqual({
    url: "http://backend.test/internal/routing/subscriptions/unavailable",
    body: expect.objectContaining({ credential_id: "cred_a", link_grant_id: "lgr_1" }),
  });
});

test("an app registers without a key, sees its grant, and revokes it", async () => {
  const calls = answer(201, {
    client_id: "lnk_open",
    name: "Open",
    redirect_uris: ["https://app.example/cb"],
    confidential: false,
    client_secret: null,
  });
  expect(await hostedLink.registerApp({ name: "Open", redirectUris: ["https://app.example/cb"] })).toEqual({
    clientId: "lnk_open",
    name: "Open",
    redirectUris: ["https://app.example/cb"],
    confidential: false,
  });
  expect(calls[0]!.body).toEqual({ name: "Open", redirect_uris: ["https://app.example/cb"], confidential: false });

  answer(200, {
    grant: {
      id: "lgr_1",
      client_id: "lnk_open",
      app_name: "Open",
      created_at: "2026-11-13T00:00:00Z",
      subscriptions: [{
        id: "cred_a",
        kind: "openai_codex",
        title: "ChatGPT",
        provider: "openai_codex",
        name: "OPENAI_CODEX_OAUTH_TOKEN",
        label: null,
        account_email: "a@example.com",
        unavailable_until: "2026-11-14T00:00:00Z",
        usage: [{ minutes: 300, utilization: 0.4, resets_at: "2026-11-13T05:00:00Z" }],
        budget: [{ window_minutes: 10080, max_share: 0.5, used_share: 0.2, resets_at: "2026-11-16T00:00:00Z" }],
      }, {
        id: "cred_k",
        kind: "api_key",
        title: "OpenRouter",
        provider: "openrouter",
        name: "PROVIDER_OPENROUTER_1",
        label: "Key ending 4f2a",
        account_email: null,
        unavailable_until: null,
        usage: [],
        budget: [],
      }],
      budget: [{ window_minutes: 10080, max_share: 0.5 }],
      user: { email: "me@example.com", name: null },
    },
  });
  expect(await hostedLink.grant("dlk_at_1")).toEqual({
    id: "lgr_1",
    clientId: "lnk_open",
    appName: "Open",
    createdAt: "2026-11-13T00:00:00Z",
    subscriptions: [{
      id: "cred_a",
      provider: "openai_codex",
      name: "OPENAI_CODEX_OAUTH_TOKEN",
      label: null,
      accountEmail: "a@example.com",
      unavailableUntil: "2026-11-14T00:00:00Z",
      usage: [{ minutes: 300, utilization: 0.4, resetsAt: "2026-11-13T05:00:00Z" }],
      budget: [{ windowMinutes: 10080, maxShare: 0.5, usedShare: 0.2, resetsAt: "2026-11-16T00:00:00Z" }],
    }, {
      // An API key: the gateway's `api_key` provider, named for its provider.
      id: "cred_k",
      provider: "api_key",
      apiKeyProvider: "openrouter",
      name: "OpenRouter",
      label: "Key ending 4f2a",
      accountEmail: null,
      unavailableUntil: null,
      usage: [],
      budget: [],
    }],
    budget: [{ windowMinutes: 10080, maxShare: 0.5 }],
    // The Dari account that approved it.
    user: { email: "me@example.com", name: null },
  });
  answer(200, { grant: null });
  expect(await failure(hostedLink.grant("dlk_at_unknown"))).toMatchObject({ status: 401, code: "authentication_error" });

  const revokes = answer(200, { revoked: true });
  await hostedLink.revokeToken({ clientId: "lnk_open", token: "dlk_rt_1" });
  expect(revokes).toEqual([{ url: "http://backend.test/internal/link/revoke", body: { client_id: "lnk_open", token: "dlk_rt_1" } }]);
});

test("a grant that cannot serve keeps its code and reset time", async () => {
  answer(424, {
    detail: { code: "subscription_exhausted", message: "At their usage limits.", resets_at: "2099-01-01T00:00:00+00:00" },
  });
  const error = await failure(resolveRouter({ routerId: "default", apiKey: "dlk_at_1" }));
  expect(error).toMatchObject({ status: 424, code: "subscription_exhausted", body: { resets_at: "2099-01-01T00:00:00.000Z" } });
  expect(error.headers?.["Retry-After"]).toBeDefined();
  answer(424, { detail: { code: "subscription_client_mismatch", message: "Claude Code only." } });
  expect(await failure(resolveRouter({ routerId: "default", apiKey: "dlk_at_1" }))).toMatchObject({
    status: 424,
    code: "subscription_client_mismatch",
  });
});

test("a dead link token says why, at resolve and at the grant", async () => {
  const revoked = { code: "grant_revoked", message: "The user revoked this Dari Link grant.", revoked_by: "user", revoked_at: "2026-11-13T01:00:00+00:00" };
  answer(401, { detail: revoked });
  for (const call of [resolveRouter({ routerId: "default", apiKey: "dlk_at_1" }), hostedLink.grant("dlk_at_1")]) {
    const error = await failure(call);
    expect(error).toMatchObject({ status: 401, code: "grant_revoked" });
    expect(error.body).toEqual({ revoked_by: "user", revoked_at: "2026-11-13T01:00:00+00:00" });
  }
  answer(401, { detail: { code: "link_token_expired", message: "This Dari Link token expired." } });
  expect(await failure(resolveRouter({ routerId: "default", apiKey: "dlk_at_1" }))).toMatchObject({
    status: 401,
    code: "link_token_expired",
  });
  // Any other key is refused as before.
  answer(401, { detail: "Missing or invalid router/API key." });
  expect((await failure(resolveRouter({ routerId: "default", apiKey: "dari_x" }))).code).toBe("routing_key_resolution_failed");
});

test("a confidential client's secret and a child token reach the control plane", async () => {
  // A client without its secret is refused as a 401 at the token endpoint.
  answer(400, { detail: { code: "invalid_client", message: "Unknown client, or a missing or wrong client secret." } });
  expect(await failure(hostedLink.refresh({ clientId: "lnk_1", refreshToken: "dlk_rt_1" }))).toMatchObject({
    status: 401,
    code: "invalid_client",
  });
  answer(400, { detail: { code: "refresh_race", message: "Just rotated." } });
  expect((await failure(hostedLink.refresh({ clientId: "lnk_1", refreshToken: "dlk_rt_1" }))).code).toBe("refresh_race");

  const calls = answer(200, { access_token: "dlk_ct_1", expires_in: 43200, grant_id: "lgr_1" });
  const child = await hostedLink.exchangeToken({
    clientId: "lnk_1",
    clientSecret: "dlk_cs_1",
    subjectToken: "dlk_at_1",
    models: [{ model: "openai/gpt-5.5", thinking: "high" }, { model: "openai/gpt-5.4" }],
    expiresIn: 43200,
    tags: { run: "r1" },
  });
  expect(child).toEqual({ accessToken: "dlk_ct_1", expiresIn: 43200, grantId: "lgr_1" });
  expect(calls).toEqual([{
    url: "http://backend.test/internal/link/token/exchange",
    body: {
      client_id: "lnk_1",
      client_secret: "dlk_cs_1",
      subject_token: "dlk_at_1",
      models: [{ model: "openai/gpt-5.5", thinking: "high" }, { model: "openai/gpt-5.4", thinking: null }],
      expires_in: 43200,
      tags: { run: "r1" },
    },
  }]);
});

test("an authorization request is validated and sent to the Dari app's consent page", async () => {
  const app = { client_id: "lnk_1", name: "Notes", redirect_uris: ["https://app.example/cb"], confidential: false };
  const calls = answer(200, { app });
  const query = new URLSearchParams({
    response_type: "code",
    client_id: "lnk_1",
    redirect_uri: "https://app.example/cb",
    code_challenge: "c".repeat(43),
    code_challenge_method: "S256",
    state: "s1",
    response_mode: "web_message",
    client: "codex",
    plans: "openai_codex api_key",
    key_providers: "openrouter anthropic",
  });
  const platform = { link: hostedLink } as GatewayPlatform;
  const response = await handleLinkRequest(new Request(`https://routing.test/v1/link/authorize?${query}`), platform);
  expect(response.status).toBe(303);
  const location = new URL(response.headers.get("location")!);
  expect(`${location.origin}${location.pathname}`).toBe("https://app.dari.dev/link/authorize");
  expect(Object.fromEntries(location.searchParams)).toEqual(Object.fromEntries(query));
  expect(calls).toEqual([{ url: "http://backend.test/internal/link/apps/lookup", body: { client_id: "lnk_1" } }]);

  // An unregistered redirect URI is refused here, never sent on.
  query.set("redirect_uri", "https://evil.example/cb");
  const refused = await handleLinkRequest(new Request(`https://routing.test/v1/link/authorize?${query}`), platform);
  expect(refused.status).toBe(400);

  // The gateway takes no approval itself: there is no key to paste.
  const submit = await handleLinkRequest(
    new Request("https://routing.test/v1/link/authorize", { method: "POST", body: "decision=signin&api_key=dari_x" }),
    platform,
  );
  expect(submit.status).toBe(404);

  process.env.DARI_APP_URL = "https://preview.example/";
  expect(hostedLink.approval).toEqual({
    consentUrl: "https://preview.example/link/authorize",
    connectedAppsUrl: "https://preview.example/credentials?section=connected-apps",
  });
  delete process.env.DARI_APP_URL;
});

test("a grant's usage is read from the control plane by tag and time", async () => {
  const totals = { requests: 2, errors: 1, input_tokens: 20, output_tokens: 4, cache_read_tokens: 8, cache_write_tokens: 1 };
  const counts = { requests: 2, errors: 1, inputTokens: 20, outputTokens: 4, cacheReadTokens: 8, cacheWriteTokens: 1 };
  const calls = answer(200, {
    usage: {
      ...totals,
      by_model: [{ model: "openai/gpt-5.5", thinking: "high", ...totals }],
      by_tag: [{ value: "7", ...totals }],
    },
  });
  const since = new Date("2026-11-13T00:00:00.000Z");
  const usage = await hostedLink.usage({ accessToken: "dlk_at_1", tags: { run: "r1" }, since, groupByTag: "trial" });
  // Hosted Dari cannot say when its counts are complete.
  expect(usage).toEqual({
    ...counts,
    byModel: [{ model: "openai/gpt-5.5", thinking: "high", ...counts }],
    byTag: [{ value: "7", ...counts }],
    completeThrough: null,
  });
  expect(calls).toEqual([{
    url: "http://backend.test/internal/link/usage",
    body: { access_token: "dlk_at_1", tags: { run: "r1" }, since: "2026-11-13T00:00:00.000Z", group_by_tag: "trial" },
  }]);

  // The user sets a grant's budget with their key.
  const budget = answer(200, { updated: true });
  expect(await hostedLink.setBudget({ apiKey: "dari_personal", grantId: "lgr_1", budget: [] })).toBe(true);
  expect(budget[0]).toEqual({
    url: "http://backend.test/internal/link/grants/budget",
    body: { api_key: "dari_personal", grant_id: "lgr_1", budget: [] },
  });

  // One request, by the id its response named.
  const one = answer(200, { usage: { ...totals, by_model: [] } });
  await hostedLink.usage({ accessToken: "dlk_at_1", tags: {}, requestId: "req_1" });
  expect(one[0]!.body).toEqual({ access_token: "dlk_at_1", tags: {}, request_id: "req_1" });

  answer(200, { usage: null });
  expect(await failure(hostedLink.usage({ accessToken: "dlk_at_x", tags: {} }))).toMatchObject({ status: 401 });
  answer(403, { detail: { code: "permission_denied", message: "A child token cannot read its grant or its usage." } });
  expect(await failure(hostedLink.usage({ accessToken: "dlk_ct_1", tags: {} }))).toMatchObject({
    status: 403,
    code: "permission_denied",
  });
});
