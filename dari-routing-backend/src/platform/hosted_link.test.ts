import type { SQL } from "bun";
import { afterAll, afterEach, beforeAll, beforeEach, expect, test } from "bun:test";
import { HttpError } from "@mupt-ai/dari-gateway/http/errors";

import { handleLinkRequest } from "@mupt-ai/dari-gateway/link/endpoints";
import { linkHash } from "@mupt-ai/dari-gateway/link/grants";
import type { GatewayPlatform, SubscriptionHold } from "@mupt-ai/dari-gateway/platform/platform";

import { newId } from "../db/ids";
import { TEST_DATABASE_URL, adminSql, describeWithDatabase, seedOrganization } from "../db/test_support";
import { credentialCipher } from "../credentials/cipher";
import { hostedLink, hostedLinkStore } from "./hosted_link";
import { createHostedPlatform, hostedResolveRouter } from "./hosted_platform";
import { resolveOverFetch } from "./resolve_test_support";
import type { SubscriptionHoldRequest } from "./hosted_subscriptions";

// The Link store opens the process's pool on first use; here, the test
// database, with credentials and sign-in tickets sealed by the test cipher.
if (TEST_DATABASE_URL) {
  process.env.DARI_ROUTING_DATABASE_URL = TEST_DATABASE_URL;
  process.env.CREDENTIALS_CIPHER_BACKEND = "insecure";
}

const originalFetch = globalThis.fetch;

beforeEach(() => {
  process.env.DARI_ROUTING_INTERNAL_TOKEN = "internal-token";
});

afterEach(() => {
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

// The control plane's remaining internal paths: each internal Link path (and
// any other internal path in full) answers with its body, or with the
// Response given for it. Link's storage is the database, never these.
function controlPlane(routes: Record<string, unknown>, calls: Call[] = []) {
  globalThis.fetch = (async (url: string, init: RequestInit) => {
    const path = new URL(url).pathname.replace("/internal/link/", "");
    calls.push({ url: path, body: JSON.parse(String(init.body)) });
    if (!(path in routes)) return Response.json({ detail: "unexpected" }, { status: 500 });
    const route = routes[path];
    return route instanceof Response ? route : Response.json(route);
  }) as unknown as typeof fetch;
  return calls;
}

// Resolve, answered by the fetch mock at its path.
const resolveRouter = hostedResolveRouter(resolveOverFetch);
const RESOLVE = "/routers/default/resolve";
const HOUR = 3_600_000;

async function failure(promise: Promise<unknown>): Promise<HttpError> {
  try {
    await promise;
  } catch (error) {
    if (error instanceof HttpError) return error;
    throw error;
  }
  throw new Error("expected a failure");
}

test("a hold under a Link grant asks about the grant's plans only", async () => {
  const holds: SubscriptionHoldRequest[] = [];
  const platform = createHostedPlatform({
    markUnavailable: async (hold) => {
      holds.push(hold);
      return false;
    },
    next: async () => undefined,
    recordUsage: async () => {},
  });
  const next = await platform.markSubscriptionUnavailable({
    userId: "user_1",
    credentialId: "cred_a",
    linkGrantId: "lgr_1",
    limit: { oauthProvider: "vercel_token_pass", resetsAt: new Date("2026-11-14T00:00:00Z"), reason: "limit" },
    sources: ["plan", "key"],
    resetMinHours: 12,
  } as SubscriptionHold);
  expect(next).toBe(false);
  expect(holds).toEqual([{
    userId: "user_1",
    provider: "vercel_token_pass",
    until: new Date("2026-11-14T00:00:00Z"),
    reason: "limit",
    credentialId: "cred_a",
    linkGrantId: "lgr_1",
  }]);
});

test("without its cookie secret or the app to sign in on, the deployment connects nothing", () => {
  expect(() => hostedLink.approval.sessionSecret()).toThrow("not configured");
  expect(() => hostedLink.approval.signIn!.url()).toThrow("not configured");
});

describeWithDatabase("hosted Dari Link over the control plane's database", () => {
  let admin: SQL;
  beforeAll(() => {
    admin = adminSql();
  });
  afterAll(async () => {
    await admin.close();
  });

  // A user in their personal organization, and an app of theirs.
  async function seed({ secret }: { secret?: string } = {}) {
    const { organizationId, userId } = await seedOrganization(admin);
    await admin`UPDATE organizations SET personal_owner_user_id = ${userId} WHERE id = ${organizationId}`;
    const clientId = newId("lnk");
    await admin`
      INSERT INTO link_apps (id, name, redirect_uris, client_secret_hash)
      VALUES (${clientId}, 'Notes', '["https://app.example/cb"]'::jsonb, ${secret === undefined ? null : linkHash(secret)})
    `;
    return { organizationId, userId, clientId };
  }

  // A management key: the user's personal one, or their organization's.
  async function managementKey(organizationId: string, userId: string, { personal = true } = {}) {
    const id = newId("oak");
    const plaintext = `dari_${id}`;
    await admin`
      INSERT INTO organization_api_keys (
        id, organization_id, label, key_prefix, key_hash, key_kind, key_type, created_by_user_id, created_for_user_id
      ) VALUES (
        ${id}, ${organizationId}, 'Test', ${id}, ${new Bun.CryptoHasher("sha256").update(plaintext).digest("hex")},
        'MANUAL', 'management', ${userId}, ${personal ? userId : null}
      )
    `;
    return plaintext;
  }

  // One of the user's plans: a subscription, or an API key for `provider`.
  async function plan(userId: string, columns: { oauthProvider?: string; provider?: string; safeMetadata?: Record<string, string> }) {
    const id = newId("cred");
    await admin`
      INSERT INTO organization_credentials (
        id, owner_user_id, scope, name, provider, oauth_provider, credential_kind, ciphertext, kms_key_name,
        value_fingerprint, created_by_user_id, updated_by_user_id, safe_metadata
      ) VALUES (
        ${id}, ${userId}, 'user', ${columns.oauthProvider ? "VERCEL_TOKEN_PASS_API_KEY" : newId("PROVIDER")},
        ${columns.provider ?? null}, ${columns.oauthProvider ?? null}, ${columns.oauthProvider ? "oauth" : "secret"},
        'x', 'test-kms://local', 'f', ${userId}, ${userId}, ${JSON.stringify(columns.safeMetadata ?? {})}::jsonb
      )
    `;
    return id;
  }

  test("only an owner's or admin's key registers an app, and only a personal key manages grants", async () => {
    // Hosted Dari needs the key, so every app belongs to an organization.
    await expect(hostedLink.registerApp({ name: "Open", redirectUris: ["https://app.example/cb"], confidential: true })).rejects.toMatchObject({
      status: 401,
    });
    const { organizationId, userId } = await seed();
    const registered = await hostedLink.registerApp({
      apiKey: await managementKey(organizationId, userId, { personal: false }),
      name: "Open",
      redirectUris: ["https://app.example/cb"],
      confidential: true,
    });
    expect(registered.clientId).toStartWith("lnk_");
    // The gateway makes the client id and the secret; only the secret's hash is stored.
    const [app] = await admin`SELECT organization_id, client_secret_hash FROM link_apps WHERE id = ${registered.clientId}`;
    expect(app).toEqual({ organization_id: organizationId, client_secret_hash: linkHash(registered.clientSecret!) });

    expect(await failure(hostedLink.grants(await managementKey(organizationId, userId, { personal: false }))))
      .toMatchObject({ status: 403, code: "permission_denied" });
    expect(await failure(hostedLink.grants("dari_unknown"))).toMatchObject({ status: 401 });
  });

  type Seeded = { kind: "access" | "refresh" | "child" | "key"; expiresAt?: number | null; pins?: { model: string; thinking: string | null }[]; tags?: Record<string, string> };

  // A live grant, and tokens of it by their plaintext.
  async function grantWith(
    tokens: Record<string, Seeded>,
    options: { secret?: string; budget?: { windowMinutes: number; maxTokens: number }[]; credentialIds?: string[] } = {},
  ) {
    const seeded = await seed(options);
    const now = Date.now();
    const grantId = (await hostedLinkStore.saveGrant({
      subject: seeded.userId,
      clientId: seeded.clientId,
      redirectUri: "https://app.example/cb",
      codeHash: newId("code"),
      codeChallenge: "challenge",
      codeExpiresAt: now + 600_000,
      credentialIds: options.credentialIds ?? ["cred_a"],
      budget: options.budget ?? [],
      limits: [],
      now,
    }))!;
    await hostedLinkStore.issueTokens({
      grantId,
      tokens: Object.entries(tokens).map(([plain, token]) => ({
        tokenHash: linkHash(plain),
        kind: token.kind,
        expiresAt: token.expiresAt === undefined ? (token.kind === "access" ? now + HOUR : null) : token.expiresAt,
        ...(token.pins ? { pins: token.pins } : {}),
        ...(token.tags ? { tags: token.tags } : {}),
      })),
      now,
      forgetBefore: now - 24 * HOUR,
    });
    return { ...seeded, grantId };
  }

  async function usage(grantId: string, receivedAt: number, row: Record<string, unknown> = {}) {
    const id = newId("rrq");
    const requestId = newId("req");
    const at = new Date(receivedAt).toISOString();
    await admin`
      INSERT INTO routing_requests (id, request_id, stream, status, message_count, has_tools, instructions_present, received_at)
      VALUES (${id}, ${requestId}, false, ${row.status ?? "completed"}, 1, false, false, ${at}::timestamptz)
    `;
    await admin`
      INSERT INTO link_usage (routing_request_id, grant_id, received_at, model, thinking, tags,
        input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, cost_usd, credential_id)
      VALUES (${id}, ${grantId}, ${at}::timestamptz, 'openai/gpt-5.5', 'high',
        ${JSON.stringify(row.tags ?? {})}::jsonb, ${row.input ?? 10}, ${row.output ?? 2}, ${row.cacheRead ?? 4}, ${row.cacheWrite ?? 1},
        ${row.cost ?? null}, ${row.credentialId ?? null})
    `;
    return requestId;
  }

  test("a code exchange stores only hashes and returns the tokens, once", async () => {
    const seeded = await seed();
    const now = Date.now();
    const grantId = await hostedLinkStore.saveGrant({
      subject: seeded.userId,
      clientId: seeded.clientId,
      redirectUri: "https://app.example/cb",
      codeHash: linkHash("dlk_code_1"),
      codeChallenge: "challenge",
      codeExpiresAt: now + 600_000,
      credentialIds: ["cred_a"],
      budget: [],
      limits: [],
      now,
    });
    const exchange = () => hostedLink.exchangeCode({
      clientId: seeded.clientId,
      code: "dlk_code_1",
      redirectUri: "https://app.example/cb",
      codeChallenge: "challenge",
    });
    const tokens = await exchange();
    expect(tokens.accessToken).toStartWith("dlk_at_");
    expect(tokens.refreshToken).toStartWith("dlk_rt_");
    expect(tokens.expiresIn).toBe(3600);
    const stored = await admin`SELECT token_hash, kind FROM link_tokens WHERE grant_id = ${grantId} ORDER BY kind`;
    expect([...stored]).toEqual([
      { token_hash: linkHash(tokens.accessToken), kind: "access" },
      { token_hash: linkHash(tokens.refreshToken), kind: "refresh" },
    ]);
    // A spent code issues nothing.
    expect(await failure(exchange())).toMatchObject({ status: 400, code: "invalid_grant" });
  });

  test("an unknown or disabled client id is null and proves nothing", async () => {
    const { clientId } = await seed();
    await admin`UPDATE link_apps SET disabled_at = now() WHERE id = ${clientId}`;
    expect(await hostedLink.app(clientId)).toBeNull();
    expect(await hostedLink.app("lnk_missing")).toBeNull();
    expect(await failure(hostedLink.refresh({ clientId, refreshToken: "dlk_rt_1" }))).toMatchObject({
      status: 401,
      code: "invalid_client",
    });
  });

  test("a grant reads its budget from its requests and its keys from their rows, never a stored plan", async () => {
    const access = `dlk_at_${newId("t")}`;
    const budget = [{ windowMinutes: 10080, maxTokens: 500_000 }];
    const { grantId, clientId, userId } = await grantWith({ [access]: { kind: "access" } }, { budget });
    // Times come back as the control plane wrote them for the gateway: microseconds, and `Z`.
    const resetsAt = "2099-01-01T05:00:00.250+00:00";
    const go = await plan(userId, {
      oauthProvider: "vercel_token_pass",
      safeMetadata: { account_email: "a@example.com", usage_utilization: "0.4000", usage_resets_at: resetsAt },
    });
    const key = await plan(userId, { provider: "openrouter" });
    await admin`UPDATE link_grants SET credential_ids = ${JSON.stringify([go, key])}::jsonb WHERE id = ${grantId}`;
    const now = Date.now();
    await usage(grantId, now - HOUR, { input: 300_000, output: 12_000, cacheRead: 0, cacheWrite: 0 });
    await usage(grantId, now - 2 * HOUR, { input: 200_000, output: 0, cacheRead: 0, cacheWrite: 0 });
    const calls = controlPlane({});
    expect(await hostedLink.grant(access)).toMatchObject({
      id: grantId,
      clientId,
      appName: "Notes",
      // An API key: the gateway's `api_key` provider, named for its provider.
      // The plan the grant names serves nothing: Dari holds no plans.
      subscriptions: [{ id: key, provider: "api_key", apiKeyProvider: "openrouter", name: "OpenRouter" }],
      budget: [{ windowMinutes: 10080, maxTokens: 500_000, usedTokens: 512_000, resetsAt: new Date(now - 2 * HOUR + 10080 * 60_000).toISOString() }],
      endpoint: false,
    });
    // Nothing is asked of the control plane's API.
    expect(calls).toEqual([]);
  });

  test("a refresh token revokes its grant; a child token ends only itself; another client's is left alone", async () => {
    const refresh = `dlk_rt_${newId("t")}`;
    const child = `dlk_ct_${newId("t")}`;
    const { grantId, clientId } = await grantWith({
      [refresh]: { kind: "refresh" },
      [child]: { kind: "child", expiresAt: Date.now() + HOUR, pins: [{ model: "openai/gpt-5.5", thinking: null }] },
    });
    await hostedLink.revokeToken({ clientId, token: child });
    expect(await hostedLinkStore.tokenRecord(linkHash(child))).toBeNull();
    expect(await hostedLinkStore.grant(grantId)).not.toBeNull();

    const other = await seed();
    await hostedLink.revokeToken({ clientId: other.clientId, token: refresh });
    expect(await hostedLinkStore.grant(grantId)).not.toBeNull();

    await hostedLink.revokeToken({ clientId, token: refresh });
    expect(await hostedLinkStore.grant(grantId)).toBeNull();
    const [ended] = await admin`SELECT revoked_by FROM link_grants WHERE id = ${grantId}`;
    expect(ended.revoked_by).toBe("app");
  });

  test("a link token is checked here and resolves its grant, not the token", async () => {
    const child = `dlk_ct_${newId("t")}`;
    const access = `dlk_at_${newId("t")}`;
    const { grantId } = await grantWith({
      [child]: { kind: "child", expiresAt: Date.now() + HOUR, pins: [{ model: "openai/gpt-5.5", thinking: "high" }], tags: { run: "r1" } },
      [access]: { kind: "access" },
    });
    const resolved = { router_id: "rt_1", api_key_id: null, attributed_user_id: "usr_1", enabled_models: ["openai/gpt-5.5"] };
    const calls = controlPlane({
      [RESOLVE]: {
        ...resolved,
        link_granted: [{ kind: "vercel_token_pass", unavailable_until: null }],
        link_unserved: ["vercel-token-pass"],
        link_held: { "zai-org/GLM-5.3": "vercel_token_pass" },
        link_offline: { anthropic: ["Ada's MacBook"] },
      },
    });
    const router = await resolveRouter({ routerId: "default", apiKey: child, clientHarness: "codex" });
    expect(router).toMatchObject(resolved);
    expect(Object.keys(router)).not.toContain("link_granted");
    expect(router.link_unavailable).toEqual({
      "vercel-token-pass": {
        code: "subscription_exhausted",
        message: "The Vercel Token Pass subscriptions this Dari Link grant may use are at their usage limits.",
        resets_at: null,
      },
      "zai-org/GLM-5.3": {
        code: "subscription_exhausted",
        message: "The Vercel Token Pass subscriptions this Dari Link grant may use are at their usage limits.",
        resets_at: null,
      },
      // Its Claude plan lives on a computer that is offline.
      anthropic: { code: "link_device_offline", message: expect.stringContaining("Ada's MacBook") },
    });
    expect(calls).toEqual([{
      url: RESOLVE,
      body: {
        link_grant: { id: grantId, pins: [{ model: "openai/gpt-5.5", thinking: "high" }], tags: { run: "r1" }, credential_ids: ["cred_a"] },
        // The client, for a plan on the user's computer that serves only its own.
        client_headers: { "x-dari-client-harness": "codex" },
      },
    }]);
    // A link token serves only the default router.
    expect(await failure(resolveRouter({ routerId: "rt_other", apiKey: access }))).toMatchObject({ status: 403 });
  });

  test("a grant at its budget is refused here until its window rolls on", async () => {
    const access = `dlk_at_${newId("t")}`;
    const { grantId } = await grantWith({ [access]: { kind: "access" } }, { budget: [{ windowMinutes: 300, maxTokens: 1000 }] });
    const now = Date.now();
    await usage(grantId, now - HOUR, { input: 1200, output: 0, cacheRead: 0, cacheWrite: 0 });
    const calls = controlPlane({});
    const over = await failure(resolveRouter({ routerId: "default", apiKey: access }));
    expect(over).toMatchObject({ status: 424, code: "grant_budget_exhausted", body: { resets_at: new Date(now - HOUR + 300 * 60_000).toISOString() } });
    expect(calls).toEqual([]);
  });

  test("a dead link token says why, at resolve and at the grant", async () => {
    const access = `dlk_at_${newId("t")}`;
    const expired = `dlk_at_${newId("t")}`;
    const { grantId } = await grantWith({
      [access]: { kind: "access" },
      [expired]: { kind: "access", expiresAt: Date.now() - 1 },
    });
    expect(await failure(resolveRouter({ routerId: "default", apiKey: expired }))).toMatchObject({ status: 401, code: "link_token_expired" });
    expect(await failure(hostedLink.grant(expired))).toMatchObject({ status: 401, code: "link_token_expired" });

    await hostedLinkStore.revokeGrant(grantId, "user", Date.parse("2026-11-13T01:00:00Z"));
    const atResolve = await failure(resolveRouter({ routerId: "default", apiKey: access }));
    expect(atResolve).toMatchObject({ status: 401, code: "grant_revoked" });
    expect(atResolve.body).toEqual({ revoked_by: "user", revoked_at: "2026-11-13T01:00:00.000Z" });
    expect(await failure(hostedLink.grant(access))).toMatchObject({ status: 401, code: "grant_revoked" });

    // A grant whose user left its organization, and a token never issued, are unknown.
    const live = `dlk_at_${newId("t")}`;
    const left = await grantWith({ [live]: { kind: "access" } });
    await admin`DELETE FROM organization_memberships WHERE organization_id = ${left.organizationId} AND user_id = ${left.userId}`;
    expect(await failure(hostedLink.grant(live))).toMatchObject({ status: 401, code: "authentication_error" });
    expect(await failure(hostedLink.grant("dlk_at_unknown"))).toMatchObject({ status: 401, code: "authentication_error" });
  });

  test("a confidential client proves its secret; refreshes rotate, race, and catch reuse", async () => {
    const refresh = `dlk_rt_${newId("t")}`;
    const access = `dlk_at_${newId("t")}`;
    const secretApp = await grantWith({ [refresh]: { kind: "refresh" }, [access]: { kind: "access" } }, { secret: "dlk_cs_1" });
    for (const clientSecret of [undefined, "dlk_cs_wrong"]) {
      expect(await failure(hostedLink.refresh({ clientId: secretApp.clientId, ...(clientSecret ? { clientSecret } : {}), refreshToken: refresh })))
        .toMatchObject({ status: 401, code: "invalid_client" });
    }
    // A confidential client keeps its refresh token.
    expect((await hostedLink.refresh({ clientId: secretApp.clientId, clientSecret: "dlk_cs_1", refreshToken: refresh })).refreshToken).toBe(refresh);

    // It mints child tokens, stored by hash with their pins and tags.
    const child = await hostedLink.exchangeToken({
      clientId: secretApp.clientId,
      clientSecret: "dlk_cs_1",
      subjectToken: access,
      models: [{ model: "openai/gpt-5.5", thinking: "high" }, { model: "openai/gpt-5.4" }],
      expiresIn: 43200,
      tags: { run: "r1" },
    });
    expect(child).toEqual({ accessToken: expect.stringMatching(/^dlk_ct_/), expiresIn: 43200, grantId: secretApp.grantId });
    expect(await hostedLinkStore.tokenRecord(linkHash(child.accessToken))).toMatchObject({
      kind: "child",
      pins: [{ model: "openai/gpt-5.5", thinking: "high" }, { model: "openai/gpt-5.4", thinking: null }],
      tags: { run: "r1" },
    });
    // A child token cannot mint.
    expect((await failure(hostedLink.exchangeToken({ clientId: secretApp.clientId, clientSecret: "dlk_cs_1", subjectToken: child.accessToken, models: [{ model: "openai/gpt-5.5" }], expiresIn: 60, tags: {} }))).code)
      .toBe("invalid_grant");

    // A public client's refresh rotates the presented token.
    const publicRefresh = `dlk_rt_${newId("t")}`;
    const publicApp = await grantWith({ [publicRefresh]: { kind: "refresh" } });
    const rotated = await hostedLink.refresh({ clientId: publicApp.clientId, refreshToken: publicRefresh });
    expect(rotated.refreshToken).not.toBe(publicRefresh);
    expect((await hostedLinkStore.tokenRecord(linkHash(publicRefresh)))?.rotatedAt).toEqual(expect.any(Number));
    // Presented again at once, it lost a race; long after, it leaked and the grant ends.
    expect((await failure(hostedLink.refresh({ clientId: publicApp.clientId, refreshToken: publicRefresh }))).code).toBe("refresh_race");
    await admin`UPDATE link_tokens SET rotated_at = now() - interval '1 hour' WHERE token_hash = ${linkHash(publicRefresh)}`;
    expect((await failure(hostedLink.refresh({ clientId: publicApp.clientId, refreshToken: publicRefresh }))).code).toBe("invalid_grant");
    const [ended] = await admin`SELECT revoked_by FROM link_grants WHERE id = ${publicApp.grantId}`;
    expect(ended.revoked_by).toBe("reuse_detected");
  });

  test("the approval page runs here: the user signs in with Dari, then adds a key", async () => {
    const { userId, clientId } = await seed();
    process.env.DARI_LINK_SESSION_SECRET = "test-secret";
    process.env.DARI_WEB_APP_URL = "https://app.test/";
    try {
      const query = new URLSearchParams({
        response_type: "code",
        client_id: clientId,
        redirect_uri: "https://app.example/cb",
        code_challenge: "c".repeat(43),
        code_challenge_method: "S256",
        plans: "api_key",
        key_providers: "openrouter",
      });
      const platform = { link: hostedLink } as GatewayPlatform;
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
      // Signed out, the page asks for a phone number; Use Another Way goes to the Dari app.
      const toSignIn = await handleLinkRequest(
        new Request("https://routing.test/v1/link/authorize", {
          method: "POST",
          body: new URLSearchParams({ ...Object.fromEntries(query), decision: "sign_in" }),
        }),
        platform,
      );
      const signIn = new URL(toSignIn.headers.get("location")!);
      expect(`${signIn.origin}${signIn.pathname}`).toBe("https://app.test/link/sign-in");
      // Signing out of Link ends the Dari sign-in there too.
      expect(hostedLink.approval.signIn!.signOutUrl()).toBe("https://app.test/link/sign-out");
      const pending = toSignIn.headers.getSetCookie()[0]!.split(";")[0]!;
      // The ticket is sealed with the control plane's key, as the Dari app seals it.
      const { ciphertext: ticket } = await credentialCipher().encrypt(
        `{"issued_at":${Date.now()},"sign_in":true,"state":"${signIn.searchParams.get("state")}","user_id":"${userId}","version":1}`,
      );
      const back = await handleLinkRequest(
        new Request(`https://routing.test/v1/link/session?${new URLSearchParams({ ticket, next: signIn.searchParams.get("next")! })}`, {
          headers: { cookie: pending },
        }),
        platform,
      );
      expect(back.status).toBe(303);
      const cookie = back.headers.getSetCookie().find((value) => value.startsWith("dari_link_user="))!;
      expect(cookie).toContain("Path=/v1/link/");

      // The key is that account's, once its provider does not refuse it.
      const checked: string[] = [];
      globalThis.fetch = (async (url: string) => {
        checked.push(url);
        return new Response(null, { status: 200 });
      }) as unknown as typeof fetch;
      expect((await addKey({ cookie: cookie.split(";")[0]! })).status).toBe(303);
      expect(checked).toEqual(["https://openrouter.ai/api/v1/key"]);
      const [key] = await admin`SELECT id, provider, label FROM organization_credentials WHERE owner_user_id = ${userId}`;
      expect(key).toEqual({ id: expect.stringMatching(/^cred_/), provider: "openrouter", label: "Key ending or-1" });

      // That user's plans are theirs; approving stores the grant with a code hash.
      const html = await (await handleLinkRequest(
        new Request(`https://routing.test/v1/link/authorize?${query}`, { headers: { cookie: cookie.split(";")[0]! } }),
        platform,
      )).text();
      expect(html).toContain(key.id);
      const csrf = /name="csrf" value="([^"]+)"/.exec(html)![1]!;
      const approved = await handleLinkRequest(
        new Request("https://routing.test/v1/link/authorize", {
          method: "POST",
          headers: { cookie: cookie.split(";")[0]! },
          body: new URLSearchParams({ ...Object.fromEntries(query), decision: "approve", csrf, credential_id: key.id }),
        }),
        platform,
      );
      const code = new URL(approved.headers.get("location")!).searchParams.get("code")!;
      expect(code).toStartWith("dlk_code_");
      const [saved] = await admin`
        SELECT user_id, redirect_uri, code_challenge, credential_ids, budget, credential_limits
        FROM link_grants WHERE code_hash = ${linkHash(code)}
      `;
      expect(saved).toEqual({
        user_id: userId,
        redirect_uri: "https://app.example/cb",
        code_challenge: "c".repeat(43),
        credential_ids: [key.id],
        budget: null,
        credential_limits: null,
      });
    } finally {
      delete process.env.DARI_LINK_SESSION_SECRET;
      delete process.env.DARI_WEB_APP_URL;
    }
  });

  test("a grant's usage is totalled here from its rows, and its user manages it", async () => {
    const access = `dlk_at_${newId("t")}`;
    const child = `dlk_ct_${newId("t")}`;
    const { grantId, userId, organizationId } = await grantWith({
      [access]: { kind: "access" },
      [child]: { kind: "child", expiresAt: Date.now() + HOUR, pins: [{ model: "openai/gpt-5.5", thinking: null }] },
    });
    const since = Date.now() - 3 * HOUR;
    await usage(grantId, since + HOUR, { tags: { run: "r1", trial: "7" } });
    const one = await usage(grantId, since + HOUR, { status: "provider_error", tags: { run: "r1", trial: "7" } });
    await usage(grantId, since + HOUR, { tags: { run: "r2", trial: "8" } });
    const counts = { requests: 2, errors: 1, inputTokens: 20, outputTokens: 4, cacheReadTokens: 8, cacheWriteTokens: 2 };
    // Hosted Dari cannot say when its counts are complete.
    expect(await hostedLink.usage({ accessToken: access, tags: { run: "r1" }, since: new Date(since), groupByTag: "trial" })).toEqual({
      ...counts,
      byModel: [{ model: "openai/gpt-5.5", thinking: "high", ...counts }],
      byTag: [{ value: "7", ...counts }],
      completeThrough: null,
    });
    // One request, by the id its response named.
    expect((await hostedLink.usage({ accessToken: access, tags: {}, requestId: one })).errors).toBe(1);
    // A child token cannot read its grant's usage.
    expect(await failure(hostedLink.usage({ accessToken: child, tags: {} }))).toMatchObject({ status: 403, code: "permission_denied" });

    // The user sets a grant's budget with their personal key; another user's grant is not theirs.
    const personal = await managementKey(organizationId, userId);
    expect(await hostedLink.setBudget({ apiKey: personal, grantId, budget: [{ windowMinutes: 300, maxTokens: 9 }] })).toBe(true);
    expect((await hostedLinkStore.grant(grantId))?.budget).toEqual([{ windowMinutes: 300, maxTokens: 9 }]);
    const other = await seed();
    expect(await hostedLink.revokeGrant({ apiKey: await managementKey(other.organizationId, other.userId), grantId })).toBe(false);
    expect(await hostedLinkStore.grant(grantId)).not.toBeNull();
  });

  test("a personal endpoint is stored with its key, and its spend read back per key", async () => {
    const { userId, organizationId } = await seed();
    const stored = await plan(userId, { oauthProvider: "vercel_token_pass" });
    const openai = await plan(userId, { provider: "openai" });
    const anthropic = await plan(userId, { provider: "anthropic" });
    const apiKey = await managementKey(organizationId, userId);
    // A plan Dari stored before is no longer one to share.
    expect(await hostedLink.createEndpoint({ apiKey, name: "Cursor", credentialIds: [stored], limits: [] }).catch((error: unknown) => error))
      .toMatchObject({ status: 400 });
    const { grant, key } = await hostedLink.createEndpoint({
      apiKey,
      name: "Cursor",
      credentialIds: [openai, anthropic],
      limits: [{ credentialId: anthropic, monthlyUsd: 1 }, { credentialId: openai, monthlyUsd: 50 }],
    });
    // Only the key's hash is stored.
    expect(await hostedLinkStore.tokenRecord(linkHash(key))).toMatchObject({ kind: "key", grantId: grant.id, expiresAt: null });
    await usage(grant.id, Date.now() - 1000, { cost: 1.5, credentialId: anthropic });

    expect(await hostedLink.grant(key)).toMatchObject({
      id: grant.id,
      appName: "Cursor",
      endpoint: true,
      // Per key, by id.
      spend: [
        { credentialId: anthropic, spentUsd: 1.5, monthlyUsd: 1, reached: true },
        { credentialId: openai, spentUsd: 0, monthlyUsd: 50, reached: false },
      ].sort((a, b) => a.credentialId.localeCompare(b.credentialId)),
    });
  });
});
