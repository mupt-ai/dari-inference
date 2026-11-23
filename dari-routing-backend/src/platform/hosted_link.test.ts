import { afterEach, beforeEach, expect, test } from "bun:test";
import { HttpError } from "@mupt-ai/dari-gateway/http/errors";

import { handleLinkRequest } from "@mupt-ai/dari-gateway/link/endpoints";
import { linkHash } from "@mupt-ai/dari-gateway/link/grants";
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

type Call = { url: string; body: any };

function answer(status: number, body: unknown, calls: Call[] = []) {
  globalThis.fetch = (async (url: string, init: RequestInit) => {
    calls.push({ url, body: JSON.parse(String(init.body)) });
    return Response.json(body, { status });
  }) as unknown as typeof fetch;
  return calls;
}

// The control plane: each internal Link path (and any other internal path in
// full) answers with its body, or with the Response given for it.
function storage(routes: Record<string, unknown>, calls: Call[] = []) {
  globalThis.fetch = (async (url: string, init: RequestInit) => {
    const path = new URL(url).pathname.replace("/internal/link/", "");
    calls.push({ url: path, body: JSON.parse(String(init.body)) });
    if (!(path in routes)) return Response.json({ detail: "unexpected" }, { status: 500 });
    const route = routes[path];
    return route instanceof Response ? route : Response.json(route);
  }) as unknown as typeof fetch;
  return calls;
}

const RESOLVE = "/internal/routing/routers/default/resolve";
const PLAN = {
  id: "cred_a",
  kind: "openai_codex",
  provider: "openai_codex",
  name: "OPENAI_CODEX_OAUTH_TOKEN",
  label: null,
  account_email: "a@example.com",
  unavailable_until: null,
  usage: [],
};
const GRANT = {
  id: "lgr_1",
  client_id: "lnk_1",
  app_name: "Notes",
  user_id: "usr_1",
  credential_ids: ["cred_a"],
  created_at: "2026-11-13T00:00:00Z",
  budget: [],
};

const APP = { client_id: "lnk_1", name: "Notes", redirect_uris: ["https://app.example/cb"], confidential: false, client_secret_hash: null };
const SECRET_APP = { ...APP, confidential: true, client_secret_hash: linkHash("dlk_cs_1") };
const HOUR = 3_600_000;

function token(overrides: Record<string, unknown> = {}) {
  return {
    token: {
      kind: "access",
      expires_at: Date.now() + HOUR,
      rotated_at: null,
      pins: null,
      tags: null,
      grant_id: "lgr_1",
      client_id: "lnk_1",
      credential_ids: ["cred_a"],
      budget: [],
      revoked_at: null,
      revoked_by: null,
      usable: true,
      ...overrides,
    },
  };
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

test("a code exchange stores only hashes on the control plane and returns the tokens", async () => {
  const calls = storage({ "apps/record": { app: APP }, "codes/redeem": { grant_id: "lgr_1" } });
  const tokens = await hostedLink.exchangeCode({
    clientId: "lnk_1",
    code: "dlk_code_1",
    redirectUri: "https://app.example/cb",
    codeChallenge: "challenge",
  });
  expect(tokens.accessToken).toStartWith("dlk_at_");
  expect(tokens.refreshToken).toStartWith("dlk_rt_");
  expect(tokens.expiresIn).toBe(3600);
  // The code is spent in the same step that stores its tokens.
  expect(calls.map((call) => call.url)).toEqual(["apps/record", "codes/redeem"]);
  const issued = calls[1]!.body;
  expect(issued).toMatchObject({
    code_hash: linkHash("dlk_code_1"),
    client_id: "lnk_1",
    redirect_uri: "https://app.example/cb",
    code_challenge: "challenge",
    tokens: [{ kind: "access" }, { kind: "refresh", expires_at: null }],
  });
  expect(issued.tokens.map((entry: { token_hash: string }) => entry.token_hash)).toEqual([
    linkHash(tokens.accessToken),
    linkHash(tokens.refreshToken),
  ]);
  expect(issued.tokens[0].expires_at - issued.now).toBe(HOUR);

  // A code the control plane does not redeem issues nothing.
  const refused = storage({ "apps/record": { app: APP }, "codes/redeem": { grant_id: null } });
  expect(await failure(hostedLink.exchangeCode({ clientId: "lnk_1", code: "dlk_code_x", redirectUri: "https://app.example/cb", codeChallenge: "challenge" })))
    .toMatchObject({ status: 400, code: "invalid_grant" });
  expect(refused.map((call) => call.url)).toEqual(["apps/record", "codes/redeem"]);
});

test("control-plane refusals keep their status and code; anything else is a 502", async () => {
  answer(403, { detail: { code: "permission_denied", message: "Use your personal Dari key." } });
  expect(await failure(hostedLink.grants("dari_org"))).toMatchObject({ status: 403, code: "permission_denied" });
  answer(401, { detail: "Invalid key." });
  expect((await failure(hostedLink.grants("dari_x"))).status).toBe(401);
  answer(500, { detail: "boom" });
  expect((await failure(hostedLink.grants("dari_x"))).status).toBe(502);
  answer(200, { grants: [{ id: 1 }] });
  expect((await failure(hostedLink.grants("dari_x"))).status).toBe(502);
});

test("an unknown or disabled client id is null and proves nothing", async () => {
  storage({ "apps/record": { app: null } });
  expect(await hostedLink.app("lnk_missing")).toBeNull();
  expect(await failure(hostedLink.refresh({ clientId: "lnk_missing", refreshToken: "dlk_rt_1" }))).toMatchObject({
    status: 401,
    code: "invalid_client",
  });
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

test("an app registers with an organization key, and only with one", async () => {
  // Hosted Dari needs the key, so every app belongs to an organization.
  await expect(hostedLink.registerApp({ name: "Open", redirectUris: ["https://app.example/cb"], confidential: true })).rejects.toMatchObject({
    status: 401,
  });

  // The gateway makes the client id and the secret; the control plane stores the secret's hash.
  const calls = storage({ apps: {} });
  const registered = await hostedLink.registerApp({
    apiKey: "dak_org",
    name: "Open",
    redirectUris: ["https://app.example/cb"],
    confidential: true,
  });
  expect(registered).toMatchObject({ name: "Open", redirectUris: ["https://app.example/cb"], confidential: true });
  expect(registered.clientId).toStartWith("lnk_");
  expect(registered.clientSecret).toStartWith("dlk_cs_");
  expect(calls[0]).toEqual({
    url: "apps",
    body: {
      client_id: registered.clientId,
      name: "Open",
      redirect_uris: ["https://app.example/cb"],
      client_secret_hash: linkHash(registered.clientSecret!),
      api_key: "dak_org",
    },
  });

  // Its budget is counted here from the requests' token totals.
  const now = Date.now();
  const reads = storage({
    "tokens/record": token({ budget: [{ window_minutes: 10080, max_tokens: 500_000 }] }),
    "grants/get": { grant: { ...GRANT, credential_ids: ["cred_a", "cred_k"], budget: [{ window_minutes: 10080, max_tokens: 500_000 }] } },
    "grants/budget-uses": { uses: [{ at: now - HOUR, input_tokens: 300_000, output_tokens: 12_000, cache_read_tokens: 0, cache_write_tokens: 0 }, { at: now - 2 * HOUR, input_tokens: 200_000, output_tokens: 0, cache_read_tokens: 0, cache_write_tokens: 0 }] },
    "plans/by-id": {
      plans: [{
        ...PLAN,
        unavailable_until: "2026-11-14T00:00:00Z",
        usage: [{ minutes: 300, utilization: 0.4, resets_at: "2026-11-13T05:00:00Z" }],
      }, {
        id: "cred_k",
        kind: "api_key",
        provider: "openrouter",
        name: "PROVIDER_OPENROUTER_1",
        label: "Key ending 4f2a",
        account_email: null,
        unavailable_until: null,
        usage: [],
      }],
    },
  });
  expect(await hostedLink.grant("dlk_at_1")).toEqual({
    id: "lgr_1",
    clientId: "lnk_1",
    appName: "Notes",
    createdAt: "2026-11-13T00:00:00Z",
    subscriptions: [{
      id: "cred_a",
      provider: "openai_codex",
      name: "OPENAI_CODEX_OAUTH_TOKEN",
      label: null,
      accountEmail: "a@example.com",
      unavailableUntil: "2026-11-14T00:00:00Z",
      usage: [{ minutes: 300, utilization: 0.4, resetsAt: "2026-11-13T05:00:00Z" }],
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
    }],
    budget: [{ windowMinutes: 10080, maxTokens: 500_000, usedTokens: 512_000, resetsAt: new Date(now - 2 * HOUR + 10080 * 60_000).toISOString() }],
    endpoint: false,
    spend: [
      { credentialId: "cred_a", spentUsd: 0, requests: 0, tokens: 0, monthlyUsd: null, maxPercent: null, usedPercent: null, reached: false, resetsAt: null },
      { credentialId: "cred_k", spentUsd: 0, requests: 0, tokens: 0, monthlyUsd: null, maxPercent: null, usedPercent: null, reached: false, resetsAt: null },
    ],
  });
  // The control plane sees the token's hash and then the grant's id, never the token.
  expect(reads.slice(0, 2)).toEqual([
    { url: "tokens/record", body: { token_hash: linkHash("dlk_at_1") } },
    { url: "grants/get", body: { grant_id: "lgr_1" } },
  ]);
  expect(reads.find((call) => call.url === "grants/budget-uses")!.body).toEqual({ grant_id: "lgr_1", since: expect.any(Number) });

  // A refresh token revokes its grant; a child token ends only itself.
  const revokes = storage({ "apps/record": { app: APP }, "tokens/record": token({ kind: "refresh", expires_at: null }), "grant/end": { revoked: true } });
  await hostedLink.revokeToken({ clientId: "lnk_1", token: "dlk_rt_1" });
  expect(revokes[2]).toEqual({ url: "grant/end", body: { grant_id: "lgr_1", by: "app", now: expect.any(Number) } });
  const ended = storage({ "apps/record": { app: APP }, "tokens/record": token({ kind: "child", pins: [{ model: "openai/gpt-5.5", thinking: null }] }), "tokens/delete": {} });
  await hostedLink.revokeToken({ clientId: "lnk_1", token: "dlk_ct_1" });
  expect(ended[2]).toEqual({ url: "tokens/delete", body: { token_hash: linkHash("dlk_ct_1") } });
  // Another client's token is left alone.
  const other = storage({ "apps/record": { app: APP }, "tokens/record": token({ client_id: "lnk_other" }) });
  await hostedLink.revokeToken({ clientId: "lnk_1", token: "dlk_at_1" });
  expect(other.map((call) => call.url)).toEqual(["apps/record", "tokens/record"]);
});

test("a link token is checked here and resolves its grant, not the token", async () => {
  // The control plane gets the grant and a child token's pins, never the token.
  // What it found the grant cannot serve, the gateway words.
  const resolved = { router_id: "rt_1", api_key_id: null, attributed_user_id: "usr_1", enabled_models: ["openai/gpt-5.5"] };
  const calls = storage({
    "tokens/record": token({ kind: "child", pins: [{ model: "openai/gpt-5.5", thinking: "high" }], tags: { run: "r1" } }),
    [RESOLVE]: {
      ...resolved,
      link_granted: [{ kind: "openai_codex", unavailable_until: null }, { kind: "anthropic_claude_code", unavailable_until: null }],
      link_unserved: ["anthropic"],
      link_held: { "openai/gpt-5.4": "openai_codex" },
    },
  });
  const router = await resolveRouter({ routerId: "default", apiKey: "dlk_ct_1", clientHarness: "codex" });
  expect(router).toMatchObject(resolved);
  expect(Object.keys(router)).not.toContain("link_granted");
  expect(router.link_unavailable).toEqual({
    anthropic: {
      code: "subscription_client_mismatch",
      message: expect.stringContaining("Claude Pro/Max/Ultra plans serve only Claude Code itself"),
    },
    "openai/gpt-5.4": {
      code: "subscription_exhausted",
      message: "The ChatGPT Plus/Pro subscriptions this Dari Link grant may use are at their usage limits.",
      resets_at: null,
    },
  });
  expect(calls[1]).toEqual({
    url: RESOLVE,
    body: {
      link_grant: { id: "lgr_1", pins: [{ model: "openai/gpt-5.5", thinking: "high" }], tags: { run: "r1" }, credential_ids: ["cred_a"] },
    },
  });
  // A link token serves only the default router.
  storage({ "tokens/record": token() });
  expect(await failure(resolveRouter({ routerId: "rt_other", apiKey: "dlk_at_1" }))).toMatchObject({ status: 403 });

  // A grant at its budget is refused here until its window rolls on.
  const now = Date.now();
  const budgeted = storage({
    "tokens/record": token({ budget: [{ window_minutes: 300, max_tokens: 1000 }] }),
    "grants/budget-uses": { uses: [{ at: now - HOUR, input_tokens: 1200, output_tokens: 0, cache_read_tokens: 0, cache_write_tokens: 0 }] },
  });
  const over = await failure(resolveRouter({ routerId: "default", apiKey: "dlk_at_1" }));
  expect(over).toMatchObject({ status: 424, code: "grant_budget_exhausted", body: { resets_at: new Date(now - HOUR + 300 * 60_000).toISOString() } });
  expect(budgeted.map((call) => call.url)).toEqual(["tokens/record", "grants/budget-uses"]);

  // A grant that serves the request nothing: the control plane says what
  // it found, and the gateway says why, as on every platform.
  const served = (detail: Record<string, unknown>) => storage({
    "tokens/record": token(),
    [RESOLVE]: Response.json({ detail: { code: "link_grant_unserved", message: "Nothing served.", ...detail } }, { status: 424 }),
  });
  served({
    link_granted: [{ kind: "openai_codex", unavailable_until: "2099-01-01T00:00:00+00:00" }],
    link_unserved: ["openai"],
    link_held: {},
  });
  const error = await failure(resolveRouter({ routerId: "default", apiKey: "dlk_at_1" }));
  expect(error).toMatchObject({ status: 424, code: "subscription_exhausted", body: { resets_at: "2099-01-01T00:00:00.000Z" } });
  expect(error.headers?.["Retry-After"]).toBeDefined();
  served({ link_granted: [{ kind: "anthropic_claude_code", unavailable_until: null }], link_unserved: ["anthropic"], link_held: {} });
  expect((await failure(resolveRouter({ routerId: "default", apiKey: "dlk_at_1", clientHarness: "codex" }))).code)
    .toBe("subscription_client_mismatch");

  // Any other key goes to the control plane as before.
  const other = storage({ [RESOLVE]: Response.json({ detail: "Missing or invalid router/API key." }, { status: 401 }) });
  expect((await failure(resolveRouter({ routerId: "default", apiKey: "dari_x" }))).code).toBe("routing_key_resolution_failed");
  expect(other).toEqual([{ url: RESOLVE, body: { api_key: "dari_x" } }]);
});

test("a dead link token says why, at resolve and at the grant", async () => {
  storage({ "tokens/record": token({ revoked_at: Date.parse("2026-11-13T01:00:00Z"), revoked_by: "user" }) });
  const atResolve = await failure(resolveRouter({ routerId: "default", apiKey: "dlk_at_1" }));
  expect(atResolve).toMatchObject({ status: 401, code: "grant_revoked" });
  expect(atResolve.body).toEqual({ revoked_by: "user", revoked_at: "2026-11-13T01:00:00.000Z" });
  storage({ "tokens/record": token({ expires_at: Date.now() - 1 }) });
  expect(await failure(resolveRouter({ routerId: "default", apiKey: "dlk_at_1" }))).toMatchObject({
    status: 401,
    code: "link_token_expired",
  });

  // At the grant, the gateway reads the stored token and says why itself.
  storage({ "tokens/record": token({ revoked_at: Date.parse("2026-11-13T01:00:00Z"), revoked_by: "user" }) });
  const atGrant = await failure(hostedLink.grant("dlk_at_1"));
  expect(atGrant).toMatchObject({ status: 401, code: "grant_revoked" });
  expect(atGrant.body).toEqual({ revoked_by: "user", revoked_at: "2026-11-13T01:00:00.000Z" });
  storage({ "tokens/record": token({ expires_at: Date.now() - 1 }) });
  expect(await failure(hostedLink.grant("dlk_at_1"))).toMatchObject({ status: 401, code: "link_token_expired" });
  // A grant whose user left its organization, and a token never issued, are unknown.
  storage({ "tokens/record": token({ usable: false }) });
  expect(await failure(hostedLink.grant("dlk_at_1"))).toMatchObject({ status: 401, code: "authentication_error" });
  storage({ "tokens/record": { token: null } });
  expect(await failure(hostedLink.grant("dlk_at_unknown"))).toMatchObject({ status: 401, code: "authentication_error" });
});

test("a confidential client proves its secret, and refreshes and child tokens are stored by hash", async () => {
  // A confidential client without its secret, or with the wrong one, is refused before anything is read.
  for (const clientSecret of [undefined, "dlk_cs_wrong"]) {
    const calls = storage({ "apps/record": { app: SECRET_APP } });
    expect(await failure(hostedLink.refresh({ clientId: "lnk_1", ...(clientSecret ? { clientSecret } : {}), refreshToken: "dlk_rt_1" })))
      .toMatchObject({ status: 401, code: "invalid_client" });
    expect(calls.map((call) => call.url)).toEqual(["apps/record"]);
  }

  // A public client's refresh rotates the presented token in the same step that stores the new ones.
  const refresh = { kind: "refresh", expires_at: null };
  const rotated = storage({ "apps/record": { app: APP }, "tokens/record": token(refresh), "tokens/issue": { result: "ok" } });
  const tokens = await hostedLink.refresh({ clientId: "lnk_1", refreshToken: "dlk_rt_1" });
  expect(tokens.refreshToken).not.toBe("dlk_rt_1");
  expect(rotated[2]!.body).toMatchObject({ rotate: linkHash("dlk_rt_1"), tokens: [{ kind: "access" }, { kind: "refresh" }] });
  // Losing that step to another request is a race.
  storage({ "apps/record": { app: APP }, "tokens/record": token(refresh), "tokens/issue": { result: "race" } });
  expect((await failure(hostedLink.refresh({ clientId: "lnk_1", refreshToken: "dlk_rt_1" }))).code).toBe("refresh_race");
  // A rotated token presented long after leaked: the grant is revoked.
  const leaked = storage({ "apps/record": { app: APP }, "tokens/record": token({ ...refresh, rotated_at: Date.now() - HOUR }), "grant/end": { revoked: true } });
  expect((await failure(hostedLink.refresh({ clientId: "lnk_1", refreshToken: "dlk_rt_1" }))).code).toBe("invalid_grant");
  expect(leaked[2]).toMatchObject({ url: "grant/end", body: { grant_id: "lgr_1", by: "reuse_detected" } });
  // A confidential client keeps its refresh token.
  const kept = storage({ "apps/record": { app: SECRET_APP }, "tokens/record": token(refresh), "tokens/issue": { result: "ok" } });
  expect((await hostedLink.refresh({ clientId: "lnk_1", clientSecret: "dlk_cs_1", refreshToken: "dlk_rt_1" })).refreshToken).toBe("dlk_rt_1");
  expect(kept[2]!.body.rotate).toBeUndefined();

  const calls = storage({ "apps/record": { app: SECRET_APP }, "tokens/record": token(), "tokens/issue": { result: "ok" } });
  const child = await hostedLink.exchangeToken({
    clientId: "lnk_1",
    clientSecret: "dlk_cs_1",
    subjectToken: "dlk_at_1",
    models: [{ model: "openai/gpt-5.5", thinking: "high" }, { model: "openai/gpt-5.4" }],
    expiresIn: 43200,
    tags: { run: "r1" },
  });
  expect(child).toEqual({ accessToken: expect.stringMatching(/^dlk_ct_/), expiresIn: 43200, grantId: "lgr_1" });
  expect(calls[2]!.body).toEqual({
    grant_id: "lgr_1",
    tokens: [{
      token_hash: linkHash(child.accessToken),
      kind: "child",
      expires_at: calls[2]!.body.now + 43_200_000,
      pins: [{ model: "openai/gpt-5.5", thinking: "high" }, { model: "openai/gpt-5.4", thinking: null }],
      tags: { run: "r1" },
    }],
    now: expect.any(Number),
    forget_before: calls[2]!.body.now - 24 * 60 * 60_000,
  });
  // A child token cannot mint.
  storage({ "apps/record": { app: SECRET_APP }, "tokens/record": token({ kind: "child", pins: [{ model: "openai/gpt-5.5", thinking: null }] }) });
  expect((await failure(hostedLink.exchangeToken({ clientId: "lnk_1", clientSecret: "dlk_cs_1", subjectToken: "dlk_ct_1", models: [{ model: "openai/gpt-5.5" }], expiresIn: 60, tags: {} }))).code)
    .toBe("invalid_grant");
});

test("the approval page runs here: the user signs in with Dari, then adds a key", async () => {
  process.env.DARI_LINK_SESSION_SECRET = "test-secret";
  process.env.DARI_WEB_APP_URL = "https://app.test/";
  try {
    const query = new URLSearchParams({
      response_type: "code",
      client_id: "lnk_1",
      redirect_uri: "https://app.example/cb",
      code_challenge: "c".repeat(43),
      code_challenge_method: "S256",
      plans: "api_key",
      key_providers: "openrouter",
    });
    const platform = { link: hostedLink } as GatewayPlatform;
    storage({ "apps/record": { app: APP } });
    const page = await handleLinkRequest(new Request(`https://routing.test/v1/link/authorize?${query}`), platform);
    expect(page.status).toBe(200);
    expect(await page.text()).toContain("Notes Uses Dari To Connect Your AI API Keys");

    // Signed out, a step sends the user to sign in on the Dari app, which
    // returns them with a ticket the control plane opens.
    const addKey = (headers: Record<string, string> = {}) => handleLinkRequest(
      new Request("https://routing.test/v1/link/authorize", {
        method: "POST",
        headers,
        body: new URLSearchParams({ ...Object.fromEntries(query), decision: "add_key", key_provider: "openrouter", api_key: "sk-or-1" }),
      }),
      platform,
    );
    const toSignIn = await addKey();
    const signIn = new URL(toSignIn.headers.get("location")!);
    expect(`${signIn.origin}${signIn.pathname}`).toBe("https://app.test/link/sign-in");
    // Signing out of Link ends the Dari sign-in there too.
    expect(hostedLink.approval.signIn!.signOutUrl()).toBe("https://app.test/link/sign-out");
    const pending = toSignIn.headers.getSetCookie()[0]!.split(";")[0]!;
    const redeemed = storage({
      "sign-in/redeem": { sign_in: { user_id: "usr_me", state: signIn.searchParams.get("state"), issued_at: Date.now() } },
    });
    const back = await handleLinkRequest(
      new Request(`https://routing.test/v1/link/session?${new URLSearchParams({ ticket: "tk", next: signIn.searchParams.get("next")! })}`, {
        headers: { cookie: pending },
      }),
      platform,
    );
    expect(back.status).toBe(303);
    expect(redeemed).toEqual([{ url: "sign-in/redeem", body: { ticket: "tk" } }]);
    const cookie = back.headers.getSetCookie().find((value) => value.startsWith("dari_link_user="))!;
    expect(cookie).toContain("Path=/v1/link/");

    // The key is that account's.
    const calls = storage({ "apps/record": { app: APP }, keys: { user_id: "usr_me", credential_id: "cred_k" } });
    expect((await addKey({ cookie: cookie.split(";")[0]! })).status).toBe(303);
    expect(calls[1]).toEqual({ url: "keys", body: { user_id: "usr_me", provider: "openrouter", api_key: "sk-or-1" } });

    // That user's plans are theirs; approving stores the grant with a code hash.
    const key = { ...PLAN, id: "cred_k", kind: "api_key", provider: "openrouter", account_email: null };
    const choose = storage({ "apps/record": { app: APP }, plans: { plans: [key] } });
    const html = await (await handleLinkRequest(
      new Request(`https://routing.test/v1/link/authorize?${query}`, { headers: { cookie: cookie.split(";")[0]! } }),
      platform,
    )).text();
    expect(choose[1]).toEqual({ url: "plans", body: { user_id: "usr_me" } });
    const csrf = /name="csrf" value="([^"]+)"/.exec(html)![1]!;
    const saved = storage({ "apps/record": { app: APP }, plans: { plans: [key] }, "grants/save": { grant_id: "lgr_new" } });
    const approved = await handleLinkRequest(
      new Request("https://routing.test/v1/link/authorize", {
        method: "POST",
        headers: { cookie: cookie.split(";")[0]! },
        body: new URLSearchParams({ ...Object.fromEntries(query), decision: "approve", csrf, credential_id: "cred_k" }),
      }),
      platform,
    );
    const code = new URL(approved.headers.get("location")!).searchParams.get("code")!;
    expect(code).toStartWith("dlk_code_");
    expect(saved.find((call) => call.url === "grants/save")!.body).toEqual({
      user_id: "usr_me",
      client_id: "lnk_1",
      redirect_uri: "https://app.example/cb",
      code_hash: linkHash(code),
      code_challenge: "c".repeat(43),
      code_expires_at: expect.any(Number),
      credential_ids: ["cred_k"],
      budget: [],
      limits: [],
      now: expect.any(Number),
    });
  } finally {
    delete process.env.DARI_LINK_SESSION_SECRET;
    delete process.env.DARI_WEB_APP_URL;
  }

  // Without its cookie secret or the app to sign in on, the deployment connects nothing.
  expect(() => hostedLink.approval.sessionSecret()).toThrow("not configured");
  expect(() => hostedLink.approval.signIn!.url()).toThrow("not configured");
});

test("a grant's usage is totalled here from the control plane's rows", async () => {
  const row = { status: "completed", model: "openai/gpt-5.5", thinking: "high", input_tokens: 10, output_tokens: 2, cache_read_tokens: 4, cache_write_tokens: 1 };
  const calls = storage({
    "tokens/record": token(),
    "grant/usage": {
      records: [
        { ...row, tags: { run: "r1", trial: "7" } },
        { ...row, status: "provider_error", tags: { run: "r1", trial: "7" } },
        { ...row, tags: { run: "r2", trial: "8" } },
      ],
    },
  });
  const since = new Date("2026-11-13T00:00:00.000Z");
  const usage = await hostedLink.usage({ accessToken: "dlk_at_1", tags: { run: "r1" }, since, groupByTag: "trial" });
  const counts = { requests: 2, errors: 1, inputTokens: 20, outputTokens: 4, cacheReadTokens: 8, cacheWriteTokens: 2 };
  // Hosted Dari cannot say when its counts are complete.
  expect(usage).toEqual({
    ...counts,
    byModel: [{ model: "openai/gpt-5.5", thinking: "high", ...counts }],
    byTag: [{ value: "7", ...counts }],
    completeThrough: null,
  });
  expect(calls[1]).toEqual({ url: "grant/usage", body: { grant_id: "lgr_1", since: "2026-11-13T00:00:00.000Z" } });

  // One request, by the id its response named.
  const one = storage({ "tokens/record": token(), "grant/usage": { records: [] } });
  await hostedLink.usage({ accessToken: "dlk_at_1", tags: {}, requestId: "req_1" });
  expect(one[1]!.body).toEqual({ grant_id: "lgr_1", request_id: "req_1" });

  // A child token cannot read its grant's usage.
  storage({ "tokens/record": token({ kind: "child", pins: [{ model: "openai/gpt-5.5", thinking: null }] }) });
  expect(await failure(hostedLink.usage({ accessToken: "dlk_ct_1", tags: {} }))).toMatchObject({
    status: 403,
    code: "permission_denied",
  });

  // The user sets a grant's budget with their personal key; another user's grant is not theirs.
  const budget = storage({ manager: { user_id: "usr_1" }, "grants/get": { grant: GRANT }, "grants/update": { updated: true } });
  expect(await hostedLink.setBudget({ apiKey: "dari_personal", grantId: "lgr_1", budget: [{ windowMinutes: 300, maxTokens: 9 }] })).toBe(true);
  expect(budget).toEqual([
    { url: "manager", body: { api_key: "dari_personal" } },
    { url: "grants/get", body: { grant_id: "lgr_1" } },
    { url: "grants/update", body: { grant_id: "lgr_1", budget: [{ window_minutes: 300, max_tokens: 9 }] } },
  ]);
  const someoneElse = storage({ manager: { user_id: "usr_2" }, "grants/get": { grant: GRANT } });
  expect(await hostedLink.revokeGrant({ apiKey: "dari_other", grantId: "lgr_1" })).toBe(false);
  expect(someoneElse.map((call) => call.url)).toEqual(["manager", "grants/get"]);
});

test("a personal endpoint is stored with its key, and its spend read back per plan and key", async () => {
  const endpointGrant = {
    ...GRANT,
    id: "lgr_e",
    client_id: "lnk_personal",
    app_name: "Cursor",
    credential_ids: ["cred_a", "cred_k"],
    limits: [{ credential_id: "cred_a", max_percent: 80 }, { credential_id: "cred_k", monthly_usd: 50 }],
  };
  const resetsAt = new Date(Date.now() + 3_600_000).toISOString();
  const plans = [
    { ...PLAN, usage: [{ minutes: 300, utilization: 0.85, resets_at: resetsAt }] },
    { ...PLAN, id: "cred_k", kind: "api_key", provider: "openai", name: "PROVIDER_OPENAI_1" },
  ];
  const calls = storage({
    manager: { user_id: "usr_1" },
    plans: { plans },
    "plans/by-id": { plans },
    "grants/create-endpoint": { grant_id: "lgr_e" },
    "grants/get": { grant: endpointGrant },
    "grants/budget-uses": {
      uses: [
        { at: Date.now(), input_tokens: 1, output_tokens: 1, cache_read_tokens: 0, cache_write_tokens: 0, cost_usd: 1.5, credential_id: "cred_a" },
        { at: Date.now(), input_tokens: 1, output_tokens: 1, cache_read_tokens: 0, cache_write_tokens: 0, cost_usd: null, credential_id: null },
      ],
    },
  });
  const { grant, key } = await hostedLink.createEndpoint({
    apiKey: "dari_session",
    name: "Cursor",
    credentialIds: ["cred_k", "cred_a"],
    limits: [{ credentialId: "cred_a", maxPercent: 80 }, { credentialId: "cred_k", monthlyUsd: 50 }],
  });

  const created = calls.find((call) => call.url === "grants/create-endpoint")!.body;
  expect(created).toEqual({
    user_id: "usr_1",
    name: "Cursor",
    credential_ids: ["cred_a", "cred_k"],
    limits: [{ credential_id: "cred_a", max_percent: 80 }, { credential_id: "cred_k", monthly_usd: 50 }],
    // Only the key's hash is stored.
    key: { token_hash: linkHash(key), kind: "key", expires_at: null },
    now: expect.any(Number),
  });
  expect(grant).toMatchObject({
    id: "lgr_e",
    appName: "Cursor",
    endpoint: true,
    spend: [
      { credentialId: "cred_a", spentUsd: 1.5, maxPercent: 80, usedPercent: 85, reached: true, resetsAt },
      { credentialId: "cred_k", spentUsd: 0, monthlyUsd: 50, reached: false },
    ],
  });
});
