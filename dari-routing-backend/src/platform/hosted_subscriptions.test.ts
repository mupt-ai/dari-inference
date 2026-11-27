import type { SQL } from "bun";
import { afterAll, beforeAll, expect, test } from "bun:test";

import { credentialCipher } from "../credentials/cipher";
import type { RoutingDb } from "../db/client";
import { newId } from "../db/ids";
import { adminSql, describeWithDatabase, seedOrganization, writerSql } from "../db/test_support";
import { hostedSubscriptions } from "./hosted_subscriptions";

const cipher = credentialCipher({ CREDENTIALS_CIPHER_BACKEND: "insecure" });
const HOUR = 3_600_000;

type Answer = { status?: number; body: unknown };
type Call = { url: string; method: string; body: unknown };

describeWithDatabase("hosted subscriptions", () => {
  let admin: SQL;
  let writer: SQL;
  let answers: Map<string, Answer[]>;
  let calls: Call[];
  let connectionsInUse = 0;
  const callsHoldingConnection: string[] = [];
  let subscriptions: ReturnType<typeof hostedSubscriptions>;

  beforeAll(async () => {
    admin = adminSql();
    writer = await writerSql();
    // Counts connections in use, so a provider call made while one is held shows.
    const db: RoutingDb = {
      run: async (use) => {
        connectionsInUse += 1;
        try {
          return await use(writer);
        } finally {
          connectionsInUse -= 1;
        }
      },
      close: async () => {},
    };
    subscriptions = hostedSubscriptions(() => db, {
      cipher: () => cipher,
      // Providers answer from `answers`, by URL, in order; anything else fails the test.
      fetch: async (url, init) => {
        calls.push({ url, method: init.method ?? "GET", body: init.body ? JSON.parse(String(init.body)) : null });
        if (connectionsInUse > 0) callsHoldingConnection.push(url);
        const answer = answers.get(url)?.shift();
        if (!answer) throw new Error(`unexpected provider call ${url}`);
        return Response.json(answer.body, { status: answer.status ?? 200 });
      },
    });
  });
  afterAll(async () => {
    // No provider call ran while a pooled connection was held.
    expect(callsHoldingConnection).toEqual([]);
    await admin.close();
    await writer.close();
  });

  const reset = (routes: Record<string, Answer[]> = {}) => {
    answers = new Map(Object.entries(routes));
    calls = [];
  };

  const bundle = (provider: string, accessToken: string, expiresAt: Date, accountId: string | null = null) =>
    JSON.stringify({
      access_token: accessToken,
      account_id: accountId,
      expires_at: expiresAt.getTime() / 1000,
      provider,
      refresh_token: `rt_${accessToken}`,
      version: 1,
    });

  const connect = async (
    userId: string,
    provider: string,
    options: {
      createdAt: string;
      token?: string;
      expiresAt?: Date;
      accountId?: string;
      until?: Date;
      activatedAt?: string;
    },
  ) => {
    const id = newId("cred");
    const token = options.token ?? `tok_${id}`;
    const { ciphertext, keyName } = await cipher.encrypt(
      bundle(provider, token, options.expiresAt ?? new Date(Date.now() + 10 * HOUR), options.accountId ?? null),
    );
    await admin`
      INSERT INTO organization_credentials (
        id, owner_user_id, scope, name, ciphertext, kms_key_name, value_fingerprint, created_by_user_id,
        updated_by_user_id, credential_kind, oauth_provider, created_at, unavailable_until,
        subscription_activated_at
      ) VALUES (
        ${id}, ${userId}, 'user', ${id}, ${ciphertext}, ${keyName}, 'fp', ${userId}, ${userId}, 'oauth', ${provider},
        ${options.createdAt}::timestamptz, ${options.until?.toISOString() ?? null}::timestamptz,
        ${options.activatedAt ?? null}::timestamptz
      )
    `;
    return id;
  };

  const row = async (id: string) => {
    const [found] = await admin`
      SELECT unavailable_until, unavailable_reason, subscription_activated_at, model_holds, safe_metadata,
        ciphertext, value_fingerprint, last_used_at
      FROM organization_credentials WHERE id = ${id}
    `;
    return found as Record<string, any>;
  };

  const user = async () => (await seedOrganization(admin)).userId;
  // Plans only: never spend a reset. Plan then reset: spend one for any wait.
  const NO_RESET = { sources: ["plan" as const], resetMinHours: 24 };
  const SPEND = { sources: ["plan" as const, "reset" as const], resetMinHours: 0 };

  test("a hold activates the next plan in connection order and only ever grows", async () => {
    reset();
    const userId = await user();
    const first = await connect(userId, "anthropic_claude_code", { createdAt: "2026-01-01T00:00:00.000001Z" });
    const second = await connect(userId, "anthropic_claude_code", { createdAt: "2026-01-01T00:00:00.000002Z" });
    const later = new Date(Date.now() + 5 * HOUR);

    const hold = { userId, provider: "anthropic_claude_code" as const, reason: "limit", credentialId: first };
    expect(await subscriptions.markUnavailable({ resetPolicy: NO_RESET, ...hold, until: later })).toBe(true);
    expect((await row(first)).unavailable_until).toEqual(later);
    expect((await row(first)).unavailable_reason).toBe("limit");
    expect((await row(second)).subscription_activated_at).not.toBeNull();

    // An earlier reset never shortens the hold.
    await subscriptions.markUnavailable({ resetPolicy: NO_RESET, ...hold, until: new Date(Date.now() + HOUR), reason: "shorter" });
    expect((await row(first)).unavailable_until).toEqual(later);
    expect((await row(first)).unavailable_reason).toBe("limit");

    // Without a credential id, the newest hold is extended, not the active plan.
    const longer = new Date(Date.now() + 9 * HOUR);
    expect(await subscriptions.markUnavailable({ resetPolicy: NO_RESET, userId, provider: "anthropic_claude_code", reason: "again", until: longer })).toBe(true);
    expect((await row(first)).unavailable_until).toEqual(longer);
    expect((await row(second)).unavailable_until).toBeNull();

    // The last plan held leaves none to serve; no reset is redeemable.
    expect(await subscriptions.markUnavailable({ resetPolicy: NO_RESET, ...hold, credentialId: second, until: later })).toBe(false);
    expect(calls).toEqual([]);

    // An unknown subscription changes nothing.
    expect(await subscriptions.markUnavailable({ resetPolicy: NO_RESET, ...hold, credentialId: "cred_missing", until: later })).toBe(false);
  });

  test("a hold waits out a control-plane refresh holding the row's lock", async () => {
    reset();
    const userId = await user();
    const first = await connect(userId, "anthropic_claude_code", { createdAt: "2026-01-01T00:00:01Z" });
    await connect(userId, "anthropic_claude_code", { createdAt: "2026-01-01T00:00:02Z" });
    const until = new Date(Date.now() + HOUR);
    let locked!: () => void;
    const lockTaken = new Promise<void>((resolve) => (locked = resolve));
    const refresh = admin.begin(async (tx) => {
      await tx`SELECT id FROM organization_credentials WHERE id = ${first} FOR UPDATE`;
      locked();
      await Bun.sleep(1_500);
    });
    await lockTaken;
    expect(await subscriptions.markUnavailable({ resetPolicy: NO_RESET,
      userId, provider: "anthropic_claude_code", reason: "limit", credentialId: first, until,
    })).toBe(true);
    await refresh;
    expect((await row(first)).unavailable_until).toEqual(until);
  });

  test("a model hold leaves the plan serving its other models, and the next plan serves the model", async () => {
    reset();
    const userId = await user();
    const first = await connect(userId, "anthropic_claude_code", { createdAt: "2026-01-01T00:00:01Z", token: "tok_first" });
    await connect(userId, "anthropic_claude_code", { createdAt: "2026-01-01T00:00:02Z", token: "tok_second" });
    const until = new Date("2099-01-01T00:00:00.123Z");

    expect(await subscriptions.markUnavailable({ resetPolicy: NO_RESET,
      userId, provider: "anthropic_claude_code", reason: "weekly", credentialId: first, until, model: "anthropic/claude-opus-4-7",
    })).toBe(true);
    expect((await row(first)).model_holds).toEqual({
      "anthropic/claude-opus-4-7": { until: "2099-01-01T00:00:00.123000+00:00", reason: "weekly" },
    });
    expect((await row(first)).unavailable_until).toBeNull();

    const next = (model: string) => subscriptions.next({ userId, provider: "anthropic_claude_code", model });
    expect(await next("anthropic/claude-opus-4-7")).toMatchObject({ apiKey: "tok_second" });
    expect(await next("anthropic/claude-sonnet-4-6")).toEqual({ credentialId: first, apiKey: "tok_first" });
    expect((await row(first)).last_used_at).not.toBeNull();
  });

  test("a Link grant fails over only among the plans it was granted", async () => {
    reset();
    const { organizationId, userId } = await seedOrganization(admin);
    const granted = await connect(userId, "openai_codex", { createdAt: "2026-01-01T00:00:01Z", token: "tok_granted" });
    await connect(userId, "openai_codex", { createdAt: "2026-01-01T00:00:02Z", token: "tok_other" });
    const appId = newId("lnk");
    await admin`INSERT INTO link_apps (id, name, redirect_uris) VALUES (${appId}, 'App', '[]'::jsonb)`;
    const grantId = newId("lgr");
    await admin`
      INSERT INTO link_grants (id, app_id, user_id, organization_id, credential_ids)
      VALUES (${grantId}, ${appId}, ${userId}, ${organizationId}, ${JSON.stringify([granted])}::jsonb)
    `;
    const request = { userId, provider: "openai_codex" as const, model: "openai/gpt-5.5", linkGrantId: grantId };
    expect(await subscriptions.next(request)).toEqual({ credentialId: granted, apiKey: "tok_granted" });
    expect(await subscriptions.next({ ...request, userId: await user() })).toBeUndefined();

    // Codex's own report is read for the held plan; it adds nothing here.
    reset({ "https://chatgpt.com/backend-api/wham/usage": [{ status: 500, body: {} }, { status: 500, body: {} }] });
    expect(await subscriptions.markUnavailable({ resetPolicy: NO_RESET,
      userId, provider: "openai_codex", reason: "limit", credentialId: granted,
      until: new Date(Date.now() + HOUR), linkGrantId: grantId,
    })).toBe(false);
    expect(await subscriptions.next(request)).toBeUndefined();
  });

  test("usage keeps the windows a report leaves out, written as the control plane writes them", async () => {
    reset();
    const userId = await user();
    const id = await connect(userId, "anthropic_claude_code", { createdAt: "2026-01-01T00:00:00Z" });
    const fiveHour = new Date("2099-01-01T05:00:00Z");
    const week = new Date("2099-01-07T00:00:00Z");
    const report = (windows: Array<{ modelFamily?: "fable"; minutes: number; utilization: number; resetsAt: Date }>) =>
      subscriptions.recordUsage({ userId, credentialId: id, usage: { utilization: 0, resetsAt: fiveHour, windows } });

    await report([{ minutes: 10080, utilization: 0.5, resetsAt: week }, { modelFamily: "fable", minutes: 10080, utilization: 1, resetsAt: week }]);
    await report([{ minutes: 300, utilization: 0.71234, resetsAt: fiveHour }]);

    const metadata = (await row(id)).safe_metadata;
    expect(metadata).toMatchObject({
      usage_utilization: "0.7123",
      usage_resets_at: "2099-01-01T05:00:00+00:00",
      usage_windows:
        '[{"minutes": 300, "utilization": 0.7123, "resets_at": "2099-01-01T05:00:00+00:00"}, '
        + '{"minutes": 10080, "utilization": 0.5, "resets_at": "2099-01-07T00:00:00+00:00"}, '
        + '{"model_family": "fable", "minutes": 10080, "utilization": 1.0, "resets_at": "2099-01-07T00:00:00+00:00"}]',
    });
    expect(metadata.usage_observed_at).toMatch(/\+00:00$/);
  });

  test("an expiring token is refreshed once, re-encrypted, and its plan recorded", async () => {
    const userId = await user();
    const id = await connect(userId, "anthropic_claude_code", {
      createdAt: "2026-01-01T00:00:00Z",
      token: "tok_old",
      expiresAt: new Date(Date.now() + 60_000),
    });
    reset({
      "https://platform.claude.com/v1/oauth/token": [
        { body: { access_token: "tok_new", refresh_token: "rt_new", expires_in: 3600, account: { email_address: "a@example.test" } } },
      ],
      "https://api.anthropic.com/api/oauth/profile": [{ body: { organization: { organization_type: "claude_max" } } }],
    });

    const request = { userId, provider: "anthropic_claude_code" as const, model: "anthropic/claude-sonnet-4-6" };
    const [first, second] = await Promise.all([subscriptions.next(request), subscriptions.next(request)]);
    expect(first).toEqual({ credentialId: id, apiKey: "tok_new" });
    expect(second).toEqual({ credentialId: id, apiKey: "tok_new" });
    expect(calls.map((call) => call.url)).toEqual([
      "https://platform.claude.com/v1/oauth/token",
      "https://api.anthropic.com/api/oauth/profile",
    ]);
    expect(calls[0]!.body).toMatchObject({ grant_type: "refresh_token", refresh_token: "rt_tok_old" });

    const stored = await row(id);
    const plaintext = JSON.parse(await cipher.decrypt(stored.ciphertext, "test-kms://local"));
    expect(Object.keys(plaintext)).toEqual(["access_token", "account_id", "expires_at", "provider", "refresh_token", "version"]);
    expect(plaintext).toMatchObject({ access_token: "tok_new", refresh_token: "rt_new", provider: "anthropic_claude_code", version: 1 });
    expect(stored.value_fingerprint).toBe(new Bun.CryptoHasher("sha256").update("tok_new").digest("hex"));
    expect(stored.safe_metadata).toMatchObject({ account_email: "a@example.test", plan: "Max" });

    // The refreshed token now serves without another provider call, under
    // the account the refresh named.
    reset();
    expect(await subscriptions.next(request)).toEqual({ credentialId: id, apiKey: "tok_new", account: "a@example.test" });
    expect(calls).toEqual([]);
  });

  test("Codex's report lengthens the hold, and a banked reset recovers a fully held pool", async () => {
    const userId = await user();
    const id = await connect(userId, "openai_codex", { createdAt: "2026-01-01T00:00:00Z", accountId: "acct_1" });
    const weekly = Math.floor(Date.now() / 1000) + 5 * 24 * 3600;
    const blocked = {
      rate_limit: {
        allowed: false,
        limit_reached: true,
        primary_window: { used_percent: 40, reset_at: weekly - 3600 },
        secondary_window: { used_percent: 100, reset_at: weekly },
      },
      rate_limit_reset_credits: { available_count: 1 },
    };
    reset({
      "https://chatgpt.com/backend-api/wham/usage": [{ body: blocked }],
      "https://chatgpt.com/backend-api/wham/rate-limit-reset-credits": [{
        body: { credits: [
          { id: "late", reset_type: "codex_rate_limits", status: "available", expires_at: "2099-02-01" },
          { id: "soon", reset_type: "codex_rate_limits", status: "available", expires_at: "2099-01-01" },
        ] },
      }],
      "https://chatgpt.com/backend-api/wham/rate-limit-reset-credits/consume": [{ body: { code: "reset" } }],
    });

    expect(await subscriptions.markUnavailable({ resetPolicy: { ...SPEND, resetMinHours: 24 },
      userId, provider: "openai_codex", reason: "limit", credentialId: id, until: new Date(Date.now() + HOUR),
    })).toBe(true);
    const consume = calls.find((call) => call.url.endsWith("/consume"));
    expect(consume?.body).toMatchObject({ credit_id: "soon" });
    expect((consume?.body as { redeem_request_id: string }).redeem_request_id).toMatch(/^[0-9a-f-]{8}-[0-9a-f]{4}-5/);
    expect((await row(id)).unavailable_until).toBeNull();
  });

  test("Codex's report alone lengthens a hold when no reset may be spent", async () => {
    const userId = await user();
    const id = await connect(userId, "openai_codex", { createdAt: "2026-01-01T00:00:00Z", accountId: "acct_1" });
    const weekly = Math.floor(Date.now() / 1000) + 5 * 24 * 3600;
    reset({
      "https://chatgpt.com/backend-api/wham/usage": [{
        body: { rate_limit: { allowed: false, secondary_window: { used_percent: 100, reset_at: weekly } } },
      }],
    });
    expect(await subscriptions.markUnavailable({ resetPolicy: NO_RESET,
      userId, provider: "openai_codex", reason: "limit", credentialId: id, until: new Date(Date.now() + HOUR),
    })).toBe(false);
    expect((await row(id)).unavailable_until).toEqual(new Date(weekly * 1000));
  });

  test("a fully held Claude Code pool claims one banked reset on the plan out longest", async () => {
    const userId = await user();
    const soon = await connect(userId, "anthropic_claude_code", {
      createdAt: "2026-01-01T00:00:01Z", until: new Date(Date.now() + HOUR),
    });
    const late = await connect(userId, "anthropic_claude_code", { createdAt: "2026-01-01T00:00:02Z" });
    reset({
      "https://api.anthropic.com/api/oauth/usage?cedar_ember=1&skip_spend=1": [{
        body: { cedar_ember: { eligible: true, next_grant_id: "g1", grants: [{ id: "g1", usable_now: true, resets_left: 1 }] } },
      }],
      "https://api.anthropic.com/api/oauth/profile": [{ body: { organization: { uuid: "org-uuid" } } }],
      "https://api.anthropic.com/api/organizations/org-uuid/reset_rate_limits": [{ body: { result: "reset" } }],
    });

    expect(await subscriptions.markUnavailable({ resetPolicy: SPEND,
      userId, provider: "anthropic_claude_code", reason: "limit", credentialId: late, until: new Date(Date.now() + 5 * HOUR),
    })).toBe(true);
    expect(calls.at(-1)?.body).toMatchObject({ program: "cedar_ember", grant_id: "g1" });
    expect((await row(late)).unavailable_until).toBeNull();
    expect((await row(soon)).unavailable_until).not.toBeNull();
  });

  test("a reset is spent only when the model lists reset and the wait reaches the threshold", async () => {
    const weekly = Math.floor(Date.now() / 1000) + 5 * 24 * 3600;
    const codex = async (resetPolicy: { sources: Array<"plan" | "reset">; resetMinHours: number }) => {
      const userId = await user();
      const id = await connect(userId, "openai_codex", { createdAt: "2026-01-01T00:00:00Z", accountId: "acct_1" });
      reset({
        "https://chatgpt.com/backend-api/wham/usage": [{
          body: { rate_limit: { allowed: false, secondary_window: { used_percent: 100, reset_at: weekly } },
            rate_limit_reset_credits: { available_count: 1 } },
        }],
        "https://chatgpt.com/backend-api/wham/rate-limit-reset-credits": [{
          body: { credits: [{ id: "c1", reset_type: "codex_rate_limits", status: "available", expires_at: "2099-01-01" }] },
        }],
        "https://chatgpt.com/backend-api/wham/rate-limit-reset-credits/consume": [{ body: { code: "reset" } }],
      });
      await subscriptions.markUnavailable({
        resetPolicy, userId, provider: "openai_codex", reason: "limit", credentialId: id, until: new Date(Date.now() + HOUR),
      });
      return calls.some((call) => call.url.endsWith("/consume"));
    };
    // Five days out: spent at a 24 hour threshold, kept at 200 hours or without "reset".
    expect(await codex({ sources: ["plan", "reset"], resetMinHours: 24 })).toBe(true);
    expect(await codex({ sources: ["plan", "reset"], resetMinHours: 200 })).toBe(false);
    expect(await codex({ sources: ["plan"], resetMinHours: 0 })).toBe(false);
  });

  test("a Claude Code pool keeps its reset when the model does not list reset", async () => {
    const userId = await user();
    const late = await connect(userId, "anthropic_claude_code", { createdAt: "2026-01-01T00:00:02Z" });
    reset({
      "https://api.anthropic.com/api/oauth/usage?cedar_ember=1&skip_spend=1": [{
        body: { cedar_ember: { eligible: true, next_grant_id: "g1", grants: [{ id: "g1", usable_now: true, resets_left: 1 }] } },
      }],
    });
    expect(await subscriptions.markUnavailable({
      resetPolicy: NO_RESET, userId, provider: "anthropic_claude_code", reason: "limit", credentialId: late,
      until: new Date(Date.now() + 48 * HOUR),
    })).toBe(false);
    expect(calls.some((call) => call.url.includes("reset_rate_limits"))).toBe(false);
  });
});
