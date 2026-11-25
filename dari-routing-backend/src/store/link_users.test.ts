import type { SQL } from "bun";
import { afterAll, beforeAll, expect, test } from "bun:test";
import { HttpError } from "@mupt-ai/dari-gateway/http/errors";

import { InvalidSupabaseToken } from "../auth/supabase_jwt";
import { credentialCipher } from "../credentials/cipher";
import type { RoutingDb } from "../db/client";
import { newId } from "../db/ids";
import { adminSql, describeWithDatabase, seedOrganization, writerSql } from "../db/test_support";
import { type LinkUserStore, linkUserStore, membershipRole, registersApps, subscriptionPlace, usageWindows } from "./link_users";

const HOUR = 3_600_000;
const cipher = credentialCipher({ CREDENTIALS_CIPHER_BACKEND: "insecure" });

async function failure(promise: Promise<unknown>): Promise<HttpError> {
  try {
    await promise;
  } catch (error) {
    if (error instanceof HttpError) return error;
    throw error;
  }
  throw new Error("expected a failure");
}

const sha256 = (value: string) => new Bun.CryptoHasher("sha256").update(value).digest("hex");
const jwt = (claims: Record<string, unknown>) =>
  `e30.${Buffer.from(JSON.stringify(claims)).toString("base64url")}.sig`;

test("usage without per-window detail is one window; windows that reset are dropped", () => {
  const now = Date.parse("2026-11-23T00:00:00Z") * 1000;
  expect(usageWindows({ usage_utilization: "0.8000", usage_resets_at: "2026-11-23T02:00:00+00:00" }, now)).toEqual([
    { minutes: 120, utilization: 0.8, resetsAt: "2026-11-23T02:00:00Z" },
  ]);
  expect(usageWindows({ usage_utilization: "0.8000", usage_resets_at: "2026-11-22T23:00:00+00:00" }, now)).toEqual([]);
  expect(usageWindows({}, now)).toEqual([]);
  const windows = JSON.stringify([
    { minutes: 10080, utilization: 0.3, resets_at: "2026-11-25T00:00:00.250000+00:00" },
    { model_family: "fable", minutes: 10080, utilization: 0.9, resets_at: "2026-11-25T00:00:00+00:00" },
    { minutes: 300, utilization: 1, resets_at: "2026-11-22T23:00:00+00:00" },
  ]);
  expect(usageWindows({ usage_utilization: "0.3", usage_resets_at: "2026-11-25T00:00:00+00:00", usage_windows: windows }, now)).toEqual([
    { minutes: 10080, utilization: 0.3, resetsAt: "2026-11-25T00:00:00.250000Z" },
    { modelFamily: "fable", minutes: 10080, utilization: 0.9, resetsAt: "2026-11-25T00:00:00Z" },
  ]);
});

describeWithDatabase("hosted Dari Link users", () => {
  let admin: SQL;
  let writer: SQL;
  let provider: (url: string, init: RequestInit) => Promise<Response>;
  let store: LinkUserStore;
  beforeAll(async () => {
    admin = adminSql();
    writer = await writerSql();
    const db: RoutingDb = { run: (use) => use(writer), close: async () => {} };
    store = linkUserStore({
      db: () => db,
      cipher: () => cipher,
      // A session is `session.<supabase user id>.sig`; anything else is refused.
      verifyJwt: () => async (token) => {
        const [, subject] = token.split(".");
        if (!token.startsWith("session.")) throw new InvalidSupabaseToken("Signature verification failed.");
        return subject!;
      },
      fetch: (url, init) => provider(url, init),
    });
  });
  afterAll(async () => {
    await admin.close();
    await writer.close();
  });

  // A user who owns their personal organization.
  async function seedUser() {
    const { organizationId, userId } = await seedOrganization(admin);
    await admin`UPDATE organizations SET personal_owner_user_id = ${userId} WHERE id = ${organizationId}`;
    return { organizationId, userId };
  }

  async function issueKey(
    organizationId: string,
    createdBy: string,
    columns: { key_type?: string; created_for_user_id?: string } = {},
  ): Promise<string> {
    const id = newId("oak");
    const plaintext = `dari_${id}`;
    await admin`
      INSERT INTO organization_api_keys (
        id, organization_id, label, key_prefix, key_hash, key_kind, key_type, created_by_user_id, created_for_user_id
      ) VALUES (
        ${id}, ${organizationId}, 'Test', ${id}, ${sha256(plaintext)}, 'MANUAL', ${columns.key_type ?? "management"},
        ${createdBy}, ${columns.created_for_user_id ?? null}
      )
    `;
    return plaintext;
  }

  async function addPlan(userId: string, columns: Record<string, unknown>): Promise<string> {
    const id = (columns.id as string | undefined) ?? newId("cred");
    await admin`
      INSERT INTO organization_credentials (
        id, owner_user_id, scope, name, label, provider, oauth_provider, credential_kind, ciphertext, kms_key_name,
        value_fingerprint, created_by_user_id, updated_by_user_id, safe_metadata, unavailable_until, created_at, deleted_at
      ) VALUES (
        ${id}, ${userId}, 'user', ${columns.name ?? newId("NAME")}, ${columns.label ?? null}, ${columns.provider ?? null},
        ${columns.oauth_provider ?? null}, ${columns.oauth_provider ? "oauth" : "secret"}, 'x', 'test-kms://local', 'f',
        ${userId}, ${userId}, ${JSON.stringify(columns.safe_metadata ?? {})}::jsonb,
        ${columns.unavailable_until ?? null}::timestamptz, ${columns.created_at ?? new Date().toISOString()}::timestamptz,
        ${columns.deleted_at ?? null}::timestamptz
      )
    `;
    return id;
  }

  test("an app is its organization's when an owner or admin registers it, and no one's without a key", async () => {
    const { organizationId, userId } = await seedUser();
    const app = (clientId: string) => ({
      clientId,
      name: "Notes",
      redirectUris: ["https://app.example/cb"],
      confidential: true,
      clientSecretHash: "a".repeat(64),
    });
    const owned = newId("lnk");
    await store.registerApp(app(owned), await issueKey(organizationId, userId));
    const open = newId("lnk");
    await store.registerApp(app(open), undefined);
    const rows = await admin`
      SELECT id, organization_id, created_by_user_id, name, redirect_uris, client_secret_hash
      FROM link_apps WHERE id IN (${owned}, ${open}) ORDER BY id = ${owned} DESC
    `;
    expect([...rows]).toEqual([
      { id: owned, organization_id: organizationId, created_by_user_id: userId, name: "Notes", redirect_uris: ["https://app.example/cb"], client_secret_hash: "a".repeat(64) },
      { id: open, organization_id: null, created_by_user_id: null, name: "Notes", redirect_uris: ["https://app.example/cb"], client_secret_hash: "a".repeat(64) },
    ]);

    const { userId: member } = await seedOrganization(admin);
    await admin`INSERT INTO organization_memberships (organization_id, user_id, role) VALUES (${organizationId}, ${member}, 'MEMBER')`;
    const memberKey = await issueKey(organizationId, member);
    expect(await failure(store.registerApp(app(newId("lnk")), memberKey))).toMatchObject({ status: 403, code: "permission_denied" });
    expect((await failure(store.registerApp(app(newId("lnk")), "dari_unknown"))).status).toBe(401);
    // A routing key is not a management key.
    const routingKey = await issueKey(organizationId, userId, { key_type: "routing" });
    expect((await failure(store.registerApp(app(newId("lnk")), routingKey))).status).toBe(401);
  });

  test("a manager is the user of a personal key, or of a signed-in Dari app session", async () => {
    const { organizationId, userId } = await seedUser();
    expect(await store.manager(await issueKey(organizationId, userId, { created_for_user_id: userId }))).toBe(userId);
    // An organization key is no one's to grant subscriptions with.
    expect(await failure(store.manager(await issueKey(organizationId, userId)))).toMatchObject({
      status: 403,
      code: "permission_denied",
    });
    expect(await failure(store.manager("dari_unknown"))).toMatchObject({ status: 401, code: "authentication_error" });

    // seedOrganization makes the Supabase subject the user id.
    expect(await store.manager(`session.${userId}.sig`)).toBe(userId);
    expect(await failure(store.manager("session.sup_nobody.sig"))).toMatchObject({ status: 401, code: "authentication_error" });
    expect(await failure(store.manager("forged.jwt.sig"))).toMatchObject({ status: 401, code: "authentication_error" });
  });

  test("plans on computers are the ones the user's connected gateways report", async () => {
    const { organizationId, userId } = await seedUser();
    const { organizationId: otherOrganization, userId: other } = await seedUser();
    const report = (owner: string, organization: string, gateway: string, provider: string, minutesAgo: number) => admin`
      INSERT INTO local_subscriptions (id, organization_id, owner_user_id, gateway_id, gateway_name, local_id, provider, connected_at)
      VALUES (${newId("lsub")}, ${organization}, ${owner}, ${newId("gw")}, ${gateway}, ${newId("cred")}, ${provider},
        ${new Date(Date.now() - minutesAgo * 60_000).toISOString()}::timestamptz)
    `;
    await report(userId, organizationId, "studio", "meta_muse", 1);
    await report(userId, organizationId, "avyay-mbp", "anthropic_claude_code", 5);
    await report(other, otherOrganization, "elsewhere", "openai_codex", 1);
    // A computer silent for over a day is gone.
    await report(userId, organizationId, "old-laptop", "openai_codex", 1);
    await admin`UPDATE local_subscriptions SET updated_at = now() - interval '2 days' WHERE gateway_name = 'old-laptop'`;
    expect(await store.plansOnComputers!(userId)).toEqual([
      { provider: "anthropic_claude_code", computer: "avyay-mbp" },
      { provider: "meta_muse", computer: "studio" },
    ]);
  });

  test("plans are a user's live subscriptions and keys in connection order, with live holds and running windows", async () => {
    const { userId } = await seedUser();
    const { userId: other } = await seedUser();
    const now = Date.now();
    const key = await addPlan(userId, { provider: "openrouter", label: "Key ending 4f2a", created_at: new Date(now - 3 * HOUR).toISOString() });
    const held = new Date(Math.floor((now + HOUR) / 1000) * 1000 + 250).toISOString();
    const codex = await addPlan(userId, {
      name: "OPENAI_CODEX_OAUTH_TOKEN",
      oauth_provider: "openai_codex",
      safe_metadata: { account_email: "a@example.com", usage_utilization: "0.5000", usage_resets_at: new Date(now + 2 * HOUR).toISOString() },
      unavailable_until: held,
      created_at: new Date(now - 2 * HOUR).toISOString(),
    });
    const claude = await addPlan(userId, {
      name: "ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN",
      oauth_provider: "anthropic_claude_code",
      unavailable_until: new Date(now - HOUR).toISOString(),
      created_at: new Date(now - HOUR).toISOString(),
    });
    await addPlan(userId, { provider: "openai", deleted_at: new Date().toISOString() });
    const others = await addPlan(other, { provider: "anthropic" });

    const plans = await store.plans(userId);
    expect(plans.map((plan) => plan.id)).toEqual([key, codex, claude]);
    expect(plans[0]).toEqual({
      id: key,
      provider: "api_key",
      apiKeyProvider: "openrouter",
      name: "OpenRouter",
      label: "Key ending 4f2a",
      accountEmail: null,
      unavailableUntil: null,
      usage: [],
    });
    expect(plans[1]).toMatchObject({
      provider: "openai_codex",
      name: "OPENAI_CODEX_OAUTH_TOKEN",
      accountEmail: "a@example.com",
      unavailableUntil: held.replace(".250Z", ".250000Z"),
      usage: [{ minutes: 120, utilization: 0.5 }],
    });
    // A hold that has ended is none.
    expect(plans[2]).toMatchObject({ provider: "anthropic_claude_code", unavailableUntil: null });

    // By id, whoever owns them; removed ones are gone.
    expect((await store.plansWithIds([others, claude, "cred_missing"])).map((plan) => plan.id)).toEqual([claude, others]);
    expect(await store.plansWithIds([])).toEqual([]);
  });

  test("removing a plan forgets only the user's own live one", async () => {
    const { userId } = await seedUser();
    const { userId: other } = await seedUser();
    const plan = await addPlan(userId, { provider: "openrouter" });
    expect(await store.removePlan(other, plan)).toBe(false);
    expect(await store.removePlan(userId, plan)).toBe(true);
    expect(await store.removePlan(userId, plan)).toBe(false);
    const [row] = await admin`SELECT deleted_at, updated_by_user_id FROM organization_credentials WHERE id = ${plan}`;
    expect(row.deleted_at).toBeInstanceOf(Date);
    expect(row.updated_by_user_id).toBe(userId);
  });

  test("a key its provider refuses is not stored; any other is stored encrypted, as the control plane stores it", async () => {
    const { userId } = await seedUser();
    const asked: string[] = [];
    provider = async (url, init) => {
      asked.push(`${url} ${(init.headers as Record<string, string>).authorization}`);
      return new Response(null, { status: (init.headers as Record<string, string>).authorization === "Bearer sk-or-revoked" ? 401 : 200 });
    };
    expect(await failure(store.addKey(userId, "openrouter", "sk-or-revoked"))).toMatchObject({
      status: 400,
      code: "invalid_request",
      message: "openrouter rejected this API key. Check the key and try again.",
    });
    expect(await failure(store.addKey(userId, "openrouter", "   "))).toMatchObject({ status: 400, message: "The API key must be non-empty." });
    expect(await failure(store.addKey(userId, "Open Router", "sk-or-1"))).toMatchObject({ status: 400, code: "invalid_request" });
    expect(asked).toEqual(["https://openrouter.ai/api/v1/key Bearer sk-or-revoked"]);

    const added = await store.addKey(userId, " OpenRouter ", " sk-or-secret-4f2a ");
    expect(added.subject).toBe(userId);
    const [row] = await admin`
      SELECT organization_id, owner_user_id, scope, name, label, provider, auth_scheme, safe_metadata, payload_version,
        credential_kind, oauth_provider, ciphertext, kms_key_name, value_fingerprint, created_by_user_id, updated_by_user_id
      FROM organization_credentials WHERE id = ${added.credentialId}
    `;
    expect(row).toEqual({
      organization_id: null,
      owner_user_id: userId,
      scope: "user",
      name: `PROVIDER_OPENROUTER_${added.credentialId.toUpperCase().replace(/[^A-Z0-9]/g, "").slice(-12)}`,
      label: "Key ending 4f2a",
      provider: "openrouter",
      auth_scheme: "api_key",
      safe_metadata: {},
      payload_version: 1,
      credential_kind: "secret",
      oauth_provider: null,
      ciphertext: Buffer.from("sk-or-secret-4f2a").toString("base64"),
      kms_key_name: "test-kms://local",
      value_fingerprint: sha256("sk-or-secret-4f2a"),
      created_by_user_id: userId,
      updated_by_user_id: userId,
    });

    // A provider that cannot be reached never blocks a key.
    provider = async () => {
      throw new Error("offline");
    };
    expect((await store.addKey(userId, "openrouter", "sk-or-2")).credentialId).toStartWith("cred_");
  });

  // ChatGPT's device sign-in: pending until approved, then tokens for `email`.
  function codexProvider(state: { approved: boolean; email: string }) {
    const access = jwt({
      exp: Math.floor(Date.now() / 1000) + 3600,
      "https://api.openai.com/auth": {
        // Each account is its own ChatGPT workspace.
        chatgpt_account_id: state.email === "a@example.com" ? "acct_1" : `acct_${state.email}`,
        chatgpt_plan_type: "plus",
        chatgpt_subscription_active_until: "2026-12-01T00:00:00Z",
      },
    });
    provider = async (url) => {
      if (url.endsWith("/deviceauth/usercode")) return Response.json({ device_auth_id: "dev_1", user_code: "ABCD-EFGH" });
      if (url.endsWith("/deviceauth/token")) {
        return state.approved
          ? Response.json({ authorization_code: "code_1", code_verifier: "verifier_1" })
          : Response.json({}, { status: 403 });
      }
      if (url === "https://auth.openai.com/oauth/token") {
        return Response.json({ access_token: access, refresh_token: "rt_1", id_token: jwt({ email: state.email }), expires_in: 3600 });
      }
      return new Response(null, { status: 404 });
    };
    return access;
  }

  test("a subscription sign-in is sealed as the control plane seals it, and pending until the user approves", async () => {
    const { userId } = await seedUser();
    const state = { approved: false, email: "a@example.com" };
    codexProvider(state);
    const started = await store.startConnect("openai_codex");
    expect(started).toEqual({ session: expect.any(String), authorizationUrl: "https://auth.openai.com/codex/device", userCode: "ABCD-EFGH" });
    const sealed = await cipher.decrypt(started.session, cipher.keyName);
    expect(sealed).toMatch(
      /^\{"expires_at":\d+\.\d+,"flow_payload":\{"device_auth_id":"dev_1","user_code":"ABCD-EFGH"\},"link":true,"provider":"openai_codex","version":1\}$/,
    );
    expect(await store.completeConnect(userId, started.session, "")).toBeNull();

    // The control plane's own sealed sessions complete here too, and an expired one does not.
    const pythonSession = async (expiresAt: number) => (await cipher.encrypt(
      `{"expires_at":${expiresAt},"flow_payload":{"device_auth_id":"dev_1","user_code":"ABCD-EFGH"},"link":true,"provider":"openai_codex","version":1}`,
    )).ciphertext;
    expect(await failure(store.completeConnect(userId, await pythonSession(Date.now() / 1000 - 1), ""))).toMatchObject({
      status: 400,
      message: "Subscription authorization session has expired. Start again.",
    });
    state.approved = true;
    const connected = await store.completeConnect(userId, await pythonSession(Date.now() / 1000 + 600), "");
    expect(connected).toEqual({ subject: userId, credentialId: expect.stringMatching(/^cred_/) });

    // Nothing else is a session: not a sign-in ticket, a dashboard flow, or garbage.
    const ticket = (await cipher.encrypt(`{"issued_at":1,"sign_in":true,"state":"s","user_id":"${userId}","version":1}`)).ciphertext;
    const dashboard = (await cipher.encrypt(
      `{"expires_at":9999999999.0,"flow_payload":{},"organization_id":"org_1","provider":"openai_codex","user_id":"${userId}","version":1}`,
    )).ciphertext;
    for (const session of [ticket, dashboard, "not-a-session"]) {
      expect(await failure(store.completeConnect(userId, session, ""))).toMatchObject({
        status: 400,
        code: "invalid_request",
        message: "Invalid subscription authorization session.",
      });
    }

    // A user with no personal organization has nowhere to keep it.
    const { userId: orphan } = await seedOrganization(admin);
    expect(await failure(store.completeConnect(orphan, started.session, ""))).toMatchObject({
      status: 400,
      message: "This user has no personal organization.",
    });

    // A provider that is down says so.
    provider = async () => new Response(null, { status: 503 });
    expect(await failure(store.startConnect("openai_codex"))).toMatchObject({ status: 502, code: "provider_error" });
  });

  test("a connected subscription replaces the same account's, else joins the end under the next free name", async () => {
    const { userId } = await seedUser();
    const state = { approved: true, email: "a@example.com" };
    const connect = async () => {
      const access = codexProvider(state);
      const { session } = await store.startConnect("openai_codex");
      return { access, credentialId: (await store.completeConnect(userId, session, ""))!.credentialId };
    };
    const row = async (id: string) => (await admin`
      SELECT name, credential_kind, oauth_provider, ciphertext, value_fingerprint, safe_metadata, created_at, deleted_at,
        unavailable_until, model_holds, auto_redeem_resets, label
      FROM organization_credentials WHERE id = ${id}
    `)[0];

    const first = await connect();
    const stored = await row(first.credentialId);
    expect(stored).toMatchObject({
      name: "OPENAI_CODEX_OAUTH_TOKEN",
      credential_kind: "oauth",
      oauth_provider: "openai_codex",
      value_fingerprint: sha256(first.access),
      safe_metadata: {
        account_email: "a@example.com",
        plan: "Plus",
        renews_at: "2026-12-01T00:00:00+00:00",
        workspace_id: "acct_1",
        workspace_name: "Personal",
      },
      model_holds: {},
      auto_redeem_resets: false,
      label: null,
      deleted_at: null,
    });
    // The bundle the control plane decrypts and reads back.
    expect(await cipher.decrypt(stored.ciphertext, cipher.keyName)).toMatch(new RegExp(
      `^\\{"access_token":"${first.access}","account_id":"acct_1","expires_at":\\d+(\\.\\d+)?,"provider":"openai_codex","refresh_token":"rt_1","version":1\\}$`,
    ));

    // The same account again replaces it, holds and all.
    await admin`UPDATE organization_credentials SET unavailable_until = now() + interval '1 hour', label = 'Mine' WHERE id = ${first.credentialId}`;
    expect((await connect()).credentialId).toBe(first.credentialId);
    expect(await row(first.credentialId)).toMatchObject({ label: "Mine", unavailable_until: expect.any(Date) });

    // Another account is another connection.
    state.email = "b@example.com";
    const second = await connect();
    expect(second.credentialId).not.toBe(first.credentialId);
    expect((await row(second.credentialId)).name).toBe("OPENAI_CODEX_OAUTH_TOKEN_2");

    // A removed name is revived as a new connection, at the end of the order, with none of its old state.
    await store.removePlan(userId, first.credentialId);
    state.email = "c@example.com";
    const third = await connect();
    expect(third.credentialId).toBe(first.credentialId);
    const revived = await row(third.credentialId);
    expect(revived).toMatchObject({ name: "OPENAI_CODEX_OAUTH_TOKEN", deleted_at: null, unavailable_until: null, label: null });
    expect((await store.plans(userId)).map((plan) => plan.id)).toEqual([second.credentialId, third.credentialId]);
  });

  test("a sign-in ticket the Dari app sealed names its user and state; nothing else is one", async () => {
    const ticket = (await cipher.encrypt('{"issued_at":1763856000000,"sign_in":true,"state":"st_1","user_id":"usr_1","version":1}')).ciphertext;
    expect(await store.redeemSignIn(ticket)).toEqual({ subject: "usr_1", state: "st_1", issuedAt: 1763856000000 });
    const session = (await cipher.encrypt('{"expires_at":1.5,"flow_payload":{},"link":true,"provider":"openai_codex","version":1}')).ciphertext;
    for (const other of [session, "not-a-ticket", (await cipher.encrypt("[1]")).ciphertext]) {
      expect(await store.redeemSignIn(other)).toBeNull();
    }
  });
});

test("a platform admin without a membership acts as an admin", () => {
  expect(membershipRole(null)).toBeNull();
  expect(membershipRole({ role: "MEMBER", email: "avyay@mupt.ai" })).toBe("MEMBER");
  expect(membershipRole({ role: null, email: " Avyay@Mupt.ai " })).toBe("ADMIN");
  expect(membershipRole({ role: null, email: "someone@example.com" })).toBeNull();
  expect(registersApps("ADMIN") && registersApps("OWNER")).toBe(true);
  expect(registersApps("MEMBER") || registersApps(null)).toBe(false);
});

test("a connection replaces the same account or takes the first free name", () => {
  const record = (id: string, name: string, live: boolean, account_email: string | null = null, known: {
    workspace_id?: string;
    workspace_name?: string;
    plan?: string;
  } = {}) => ({
    id, name, live, credential_kind: "oauth", oauth_provider: "openai_codex", account_email,
    workspace_id: known.workspace_id ?? null, workspace_name: known.workspace_name ?? null, plan: known.plan ?? null,
  });
  const place = (records: ReturnType<typeof record>[], metadata: Record<string, string>) =>
    subscriptionPlace(records, "openai_codex", metadata);
  const signIn = { account_email: "a@example.com" };
  expect(place([record("c1", "OPENAI_CODEX_OAUTH_TOKEN", true, "a@example.com")], signIn)).toEqual({ replace: "c1" });
  expect(place([
    record("c1", "OPENAI_CODEX_OAUTH_TOKEN", true, "b@example.com"),
    record("c2", "OPENAI_CODEX_OAUTH_TOKEN_2", false, "a@example.com"),
  ], signIn)).toEqual({ name: "OPENAI_CODEX_OAUTH_TOKEN_2", revive: "c2" });
  expect(place([], {})).toEqual({ name: "OPENAI_CODEX_OAUTH_TOKEN", revive: undefined });

  // One email in two workspaces is two subscriptions; the workspace decides.
  const personal = record("c1", "OPENAI_CODEX_OAUTH_TOKEN", true, "a@example.com", { workspace_id: "ws_p", workspace_name: "Personal" });
  expect(place([personal], { ...signIn, workspace_id: "ws_team", workspace_name: "Acme" }))
    .toEqual({ name: "OPENAI_CODEX_OAUTH_TOKEN_2", revive: undefined });
  expect(place([personal], { ...signIn, workspace_id: "ws_p" })).toEqual({ replace: "c1" });
  // A sign-in whose workspace is unknown never takes over one that knows its own.
  expect(place([personal], signIn)).toEqual({ name: "OPENAI_CODEX_OAUTH_TOKEN_2", revive: undefined });
  // An older connection without a workspace matches by email, unless one side is personal and the other is not.
  const older = record("c1", "OPENAI_CODEX_OAUTH_TOKEN", true, "a@example.com", { plan: "Plus" });
  expect(place([older], { ...signIn, workspace_id: "ws_p", workspace_name: "Personal" })).toEqual({ replace: "c1" });
  expect(place([older], { ...signIn, workspace_id: "ws_team", workspace_name: "Acme" }))
    .toEqual({ name: "OPENAI_CODEX_OAUTH_TOKEN_2", revive: undefined });
});
