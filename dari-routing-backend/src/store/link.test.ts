import type { SQL } from "bun";
import { afterAll, beforeAll, expect, test } from "bun:test";
import type { LinkStore } from "@mupt-ai/dari-gateway/link/service";
import type { LinkLimit } from "@mupt-ai/dari-gateway/platform/platform";

import type { RoutingDb } from "../db/client";
import { newId } from "../db/ids";
import { adminSql, describeWithDatabase, seedOrganization, writerSql } from "../db/test_support";
import { grantIsLive, linkStore } from "./link";

const HOUR = 3_600_000;

describeWithDatabase("hosted Dari Link storage", () => {
  let admin: SQL;
  let writer: SQL;
  let store: LinkStore;
  beforeAll(async () => {
    admin = adminSql();
    writer = await writerSql();
    const db: RoutingDb = { run: (use) => use(writer), close: async () => {} };
    store = linkStore(() => db);
  });
  afterAll(async () => {
    await admin.close();
    await writer.close();
  });

  // A user whose own organization is their personal one, and an app.
  async function seedUser() {
    const { organizationId, userId } = await seedOrganization(admin);
    await admin`UPDATE organizations SET personal_owner_user_id = ${userId} WHERE id = ${organizationId}`;
    const clientId = newId("lnk");
    await admin`
      INSERT INTO link_apps (id, name, redirect_uris, client_secret_hash)
      VALUES (${clientId}, 'Notes', '["https://app.example/cb"]'::jsonb, NULL)
    `;
    return { organizationId, userId, clientId };
  }

  const token = (kind: "access" | "refresh" | "child" | "key", expiresAt: number | null = null) => ({
    tokenHash: newId("hash"),
    kind,
    expiresAt,
  });

  async function approvedGrant(now = Date.now()) {
    const seeded = await seedUser();
    const codeHash = newId("code");
    const grantId = await store.saveGrant({
      subject: seeded.userId,
      clientId: seeded.clientId,
      redirectUri: "https://app.example/cb",
      codeHash,
      codeChallenge: "challenge",
      codeExpiresAt: now + 600_000,
      credentialIds: ["cred_a"],
      budget: [{ windowMinutes: 10080, maxTokens: 9 }, { windowMinutes: 300, maxTokens: 5 }],
      limits: [],
      now,
    });
    return { ...seeded, grantId: grantId!, codeHash, now };
  }

  test("an app is its record until it is disabled", async () => {
    const { clientId } = await seedUser();
    expect(await store.appRecord(clientId)).toEqual({
      clientId,
      name: "Notes",
      redirectUris: ["https://app.example/cb"],
      confidential: false,
      clientSecretHash: null,
    });
    await admin`UPDATE link_apps SET disabled_at = now() WHERE id = ${clientId}`;
    expect(await store.appRecord(clientId)).toBeNull();
    expect(await store.appRecord("lnk_missing")).toBeNull();
  });

  test("a code is redeemed once, only as issued, with its first tokens", async () => {
    const { grantId, clientId, codeHash, now } = await approvedGrant();
    const redeem = (overrides: Record<string, unknown> = {}) => store.redeemCode({
      codeHash,
      clientId,
      redirectUri: "https://app.example/cb",
      codeChallenge: "challenge",
      tokens: [access, refresh],
      now,
      ...overrides,
    });
    const access = token("access", now + HOUR);
    const refresh = token("refresh");
    expect(await redeem({ codeChallenge: "other" })).toBeNull();
    expect(await redeem({ now: now + 700_000 })).toBeNull();
    expect(await redeem()).toBe(grantId);
    expect(await redeem()).toBeNull();

    expect(await store.tokenRecord(access.tokenHash)).toEqual({
      kind: "access",
      expiresAt: now + HOUR,
      rotatedAt: null,
      pins: null,
      tags: null,
      grantId,
      clientId,
      credentialIds: ["cred_a"],
      // Stored and read back shortest window first.
      budget: [{ windowMinutes: 300, maxTokens: 5 }, { windowMinutes: 10080, maxTokens: 9 }],
      limits: [],
      revokedAt: null,
      revokedBy: null,
      usable: true,
    });
    expect(await store.tokenRecord("unknown")).toBeNull();
  });

  test("tokens are issued all or none: a lost rotation and a revoked grant store nothing", async () => {
    const { grantId, now } = await approvedGrant();
    const refresh = token("refresh");
    const stale = token("access", now - 2 * HOUR);
    expect(await store.issueTokens({ grantId, tokens: [refresh, stale], now, forgetBefore: now - 3 * HOUR })).toBe("ok");

    // Rotating marks the refresh token and forgets what expired before the cutoff.
    const child = { ...token("child", now + HOUR), pins: [{ model: "openai/gpt-5.5", thinking: null }], tags: { run: "r1" } };
    expect(await store.issueTokens({ grantId, tokens: [child], rotate: refresh.tokenHash, now, forgetBefore: now - HOUR })).toBe("ok");
    expect((await store.tokenRecord(refresh.tokenHash))?.rotatedAt).toBe(now);
    expect(await store.tokenRecord(stale.tokenHash)).toBeNull();
    expect(await store.tokenRecord(child.tokenHash)).toMatchObject({ kind: "child", pins: child.pins, tags: { run: "r1" } });

    const lost = token("access", now + HOUR);
    expect(await store.issueTokens({ grantId, tokens: [lost], rotate: refresh.tokenHash, now, forgetBefore: now - HOUR })).toBe("race");
    expect(await store.tokenRecord(lost.tokenHash)).toBeNull();

    // Revoking deletes the refresh tokens and the code; the rest read as revoked.
    expect(await store.revokeGrant(grantId, "reuse_detected", now)).toBe(true);
    expect(await store.revokeGrant(grantId, "user", now)).toBe(false);
    expect(await store.tokenRecord(refresh.tokenHash)).toBeNull();
    expect(await store.tokenRecord(child.tokenHash)).toMatchObject({ revokedAt: now, revokedBy: "reuse_detected" });
    expect(await store.issueTokens({ grantId, tokens: [token("access")], now, forgetBefore: now })).toBe("revoked");
    expect(await store.grant(grantId)).toBeNull();

    await store.deleteToken(child.tokenHash);
    expect(await store.tokenRecord(child.tokenHash)).toBeNull();
  });

  test("a grant whose user left its organization is not usable", async () => {
    const { grantId, userId, organizationId, now } = await approvedGrant();
    const access = token("access", now + HOUR);
    await store.issueTokens({ grantId, tokens: [access], now, forgetBefore: now });
    await admin`DELETE FROM organization_memberships WHERE organization_id = ${organizationId} AND user_id = ${userId}`;
    expect((await store.tokenRecord(access.tokenHash))?.usable).toBe(false);
  });

  test("grants are saved, updated in place, listed, and changed", async () => {
    const { grantId, userId, clientId, now } = await approvedGrant();
    const save = (grant: string | undefined, subject = userId, limits: LinkLimit[] = [{ credentialId: "cred_b", maxPercent: 40 }]) => store.saveGrant({
      ...(grant === undefined ? {} : { grantId: grant }),
      subject,
      clientId,
      redirectUri: "https://app.example/cb",
      codeHash: newId("code"),
      codeChallenge: "c2",
      codeExpiresAt: now + 600_000,
      credentialIds: ["cred_b"],
      budget: [],
      limits,
      now,
    });
    expect(await save(grantId)).toBe(grantId);
    // Only the user's own live grant of this app is updated.
    const stranger = await seedUser();
    expect(await save(grantId, stranger.userId)).toBeNull();
    // A user without a personal organization has nowhere to route.
    const { userId: orgless } = await seedOrganization(admin);
    expect(await save(undefined, orgless)).toBeNull();

    const [grant] = await store.grants(userId);
    expect(grant).toEqual({
      id: grantId,
      clientId,
      appName: "Notes",
      subject: userId,
      credentialIds: ["cred_b"],
      createdAt: expect.stringMatching(/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z$/),
      budget: [],
      // The limits the user chose on the approval page are stored with the grant.
      limits: [{ credentialId: "cred_b", maxPercent: 40 }],
    });
    expect(new Date(grant!.createdAt).getTime()).toBe(now);
    // Approved again without limits, it has none.
    expect(await save(grantId, userId, [])).toBe(grantId);
    expect((await store.grant(grantId))?.limits).toEqual([]);
    expect((await store.grants(null)).some((entry) => entry.id === grantId)).toBe(true);

    expect(await store.updateGrant(grantId, {
      credentialIds: ["cred_c"],
      budget: [{ windowMinutes: 300, maxTokens: 7 }],
      limits: [{ credentialId: "cred_c", monthlyUsd: 5 }],
      name: "Renamed",
    })).toBe(true);
    expect(await store.grant(grantId)).toMatchObject({
      appName: "Renamed",
      credentialIds: ["cred_c"],
      budget: [{ windowMinutes: 300, maxTokens: 7 }],
      limits: [{ credentialId: "cred_c", monthlyUsd: 5 }],
    });
    expect(await store.updateGrant("lgr_missing", { name: "x" })).toBe(false);
  });

  test("a personal endpoint is stored live with its key", async () => {
    const { userId } = await seedUser();
    const key = token("key");
    const now = Date.now();
    const grantId = await store.createEndpoint({
      subject: userId,
      name: "Cursor",
      credentialIds: ["cred_a"],
      limits: [{ credentialId: "cred_a", maxPercent: 80 }],
      key,
      now,
    });
    expect(await store.grant(grantId)).toMatchObject({ clientId: "lnk_personal", appName: "Cursor", limits: [{ credentialId: "cred_a", maxPercent: 80 }] });
    expect(await store.tokenRecord(key.tokenHash)).toMatchObject({ kind: "key", grantId, expiresAt: null });
    // The built-in app is made once.
    await store.createEndpoint({ subject: userId, name: "Two", credentialIds: [], limits: [], key: token("key"), now });

    const { userId: orgless } = await seedOrganization(admin);
    await expect(store.createEndpoint({ subject: orgless, name: "x", credentialIds: [], limits: [], key: token("key"), now }))
      .rejects.toMatchObject({ status: 400, code: "invalid_request" });
  });

  test("a grant's usage and budget uses are read back from its requests", async () => {
    const { grantId, now } = await approvedGrant();
    const request = async (receivedAt: number, status: string, cost: number | null) => {
      const id = newId("rrq");
      const requestId = newId("req");
      await admin`
        INSERT INTO routing_requests (id, request_id, stream, status, message_count, has_tools, instructions_present, received_at)
        VALUES (${id}, ${requestId}, false, ${status}, 1, false, false, ${new Date(receivedAt).toISOString()}::timestamptz)
      `;
      await admin`
        INSERT INTO link_usage (routing_request_id, grant_id, received_at, model, thinking, tags,
          input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, cost_usd, credential_id)
        VALUES (${id}, ${grantId}, ${new Date(receivedAt).toISOString()}::timestamptz, 'openai/gpt-5.5', 'high', '{"run": "r1"}'::jsonb,
          10, 2, 4, 1, ${cost}, ${cost === null ? null : "cred_a"})
      `;
      return requestId;
    };
    const first = await request(now - 2 * HOUR, "completed", 1.5);
    await request(now - HOUR, "provider_error", null);

    const all = await store.usageRecords(grantId, {});
    expect(all).toHaveLength(2);
    expect(all).toContainEqual({
      status: "completed",
      model: "openai/gpt-5.5",
      thinking: "high",
      tags: { run: "r1" },
      inputTokens: 10,
      outputTokens: 2,
      cacheReadTokens: 4,
      cacheWriteTokens: 1,
    });
    expect(await store.usageRecords(grantId, { requestId: first })).toHaveLength(1);
    expect(await store.usageRecords(grantId, { since: new Date(now - HOUR) })).toMatchObject([{ status: "provider_error" }]);
    expect(await store.usageRecords(grantId, { until: new Date(now - HOUR) })).toMatchObject([{ status: "completed" }]);

    expect(await store.budgetUses(grantId, now - 3 * HOUR)).toEqual([
      { at: new Date(now - 2 * HOUR), inputTokens: 10, outputTokens: 2, cacheReadTokens: 4, cacheWriteTokens: 1, costUsd: 1.5, credentialId: "cred_a" },
      { at: new Date(now - HOUR), inputTokens: 10, outputTokens: 2, cacheReadTokens: 4, cacheWriteTokens: 1, costUsd: 0, credentialId: null },
    ]);
    expect(await store.budgetUses(grantId, now - HOUR)).toEqual([]);
  });
});

test("only an existing unrevoked grant is live", () => {
  expect(grantIsLive({ revoked_at: null })).toBe(true);
  expect(grantIsLive({ revoked_at: new Date() })).toBe(false);
  expect(grantIsLive(undefined)).toBe(false);
});
