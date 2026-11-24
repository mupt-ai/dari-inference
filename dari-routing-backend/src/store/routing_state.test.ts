import type { SQL } from "bun";
import { afterAll, beforeAll, expect, test } from "bun:test";

import { newId } from "../db/ids";
import { adminSql, describeWithDatabase, seedOrganization, writerSql } from "../db/test_support";
import { lookupSessionPin, recordPendingLease, recordPrefixState, upsertSessionPin } from "./routing_state";

const hash = (seed: string) => new Bun.CryptoHasher("sha256").update(seed).digest("hex");
const never = () => 1;

describeWithDatabase("routing state", () => {
  let admin: SQL;
  let writer: SQL;
  beforeAll(async () => {
    admin = adminSql();
    writer = await writerSql();
  });
  afterAll(async () => {
    await admin.close();
    await writer.close();
  });

  const seedRouter = async (zdr = false) => {
    const { organizationId, userId } = await seedOrganization(admin);
    const routerId = newId("rtr");
    await admin`
      INSERT INTO model_routers (id, organization_id, name, provider_names, created_by_user_id, zdr)
      VALUES (${routerId}, ${organizationId}, 'Test', '[]'::jsonb, ${userId}, ${zdr})
    `;
    return { organizationId, userId, routerId };
  };

  const entry = (prefixHash: string, overrides: Record<string, unknown> = {}) => ({
    prefix_hash: prefixHash,
    loose_prefix_hash: null,
    conversation_id: "hconv_1",
    model: "anthropic/claude-opus-5-5",
    message_depth: 2,
    lease_depth: 2,
    input_tokens: 10,
    cache_read_tokens: 0,
    cache_write_tokens: 0,
    prompt_tokens: 10,
    tool_choice_fp: "none",
    response_format_fp: "none",
    reason: "why",
    ...overrides,
  });

  const row = async (prefixHash: string) => {
    const [found] = await admin`
      SELECT model, reason, pending_lease_model, pending_lease_decided_at_depth, updated_at
      FROM routing_prefix_entries WHERE prefix_hash = ${prefixHash}
    `;
    return found as Record<string, unknown> | undefined;
  };

  test("a prefix entry's freshness only advances and keeps a raised lease fence", async () => {
    const { organizationId, routerId } = await seedRouter();
    const prefixHash = hash(newId("p"));
    const write = (receivedAt: string, model: string) =>
      recordPrefixState(writer, {
        organization_id: organizationId,
        router_id: routerId,
        received_at: receivedAt,
        zdr: false,
        prefix_entry: entry(prefixHash, { model }),
        touched_prefix_hash: null,
      }, never);

    expect(await write("2026-11-23T10:00:00Z", "a/one")).toBe(true);
    await admin`UPDATE routing_prefix_entries SET pending_lease_decided_at_depth = 9 WHERE prefix_hash = ${prefixHash}`;
    await write("2026-11-23T09:00:00Z", "a/older");
    expect((await row(prefixHash))!.model).toBe("a/one");
    await write("2026-11-23T11:00:00+00:00", "a/newer");
    expect(await row(prefixHash)).toMatchObject({ model: "a/newer", reason: "why", pending_lease_decided_at_depth: 9 });

    await recordPrefixState(writer, {
      organization_id: organizationId,
      router_id: routerId,
      received_at: "2026-11-23T10:30:00Z",
      zdr: false,
      prefix_entry: null,
      touched_prefix_hash: prefixHash,
    }, never);
    expect((await row(prefixHash))!.updated_at).toEqual(new Date("2026-11-23T11:00:00Z"));
    await recordPrefixState(writer, {
      organization_id: organizationId,
      router_id: routerId,
      received_at: "2026-11-23T12:00:00Z",
      zdr: false,
      prefix_entry: null,
      touched_prefix_hash: prefixHash,
    }, never);
    expect((await row(prefixHash))!.updated_at).toEqual(new Date("2026-11-23T12:00:00Z"));
  });

  test("a ZDR router's prefix entry keeps no reasons", async () => {
    const { organizationId, routerId } = await seedRouter(true);
    const prefixHash = hash(newId("p"));
    await recordPrefixState(writer, {
      organization_id: organizationId,
      router_id: routerId,
      received_at: new Date().toISOString(),
      zdr: false,
      prefix_entry: entry(prefixHash),
      touched_prefix_hash: null,
    }, never);
    expect((await row(prefixHash))!.reason).toBeNull();
  });

  test("a router of another organization is rejected and a constraint violation is not applied", async () => {
    const { routerId } = await seedRouter();
    const other = await seedOrganization(admin);
    const base = { router_id: routerId, received_at: new Date().toISOString(), zdr: false, touched_prefix_hash: null };
    await expect(
      recordPrefixState(writer, { ...base, organization_id: other.organizationId, prefix_entry: entry(hash("x")) }, never),
    ).rejects.toThrow("does not belong");

    const { organizationId, routerId: own } = await seedRouter();
    const prefixHash = hash(newId("p"));
    expect(
      await recordPrefixState(writer, {
        ...base,
        router_id: own,
        organization_id: organizationId,
        prefix_entry: entry(prefixHash, { conversation_id: "  " }),
      }, never),
    ).toBe(false);
    expect(await row(prefixHash)).toBeUndefined();
  });

  test("a sampled write sweeps expired prefix entries and idle pins", async () => {
    const { organizationId, routerId } = await seedRouter();
    const stale = hash(newId("p"));
    await recordPrefixState(writer, {
      organization_id: organizationId,
      router_id: routerId,
      received_at: new Date(Date.now() - 2 * 3600_000).toISOString(),
      zdr: false,
      prefix_entry: entry(stale),
      touched_prefix_hash: null,
    }, never);
    await upsertSessionPin(writer, { routerId, pinKey: "idle", model: "a/b", reasoningEffort: "high" });
    await admin`UPDATE routing_session_pins SET updated_at = now() - interval '31 days' WHERE router_id = ${routerId}`;
    await recordPrefixState(writer, {
      organization_id: organizationId,
      router_id: routerId,
      received_at: new Date().toISOString(),
      zdr: false,
      prefix_entry: entry(hash(newId("p"))),
      touched_prefix_hash: null,
    }, () => 0);
    expect(await row(stale)).toBeUndefined();
    expect(await admin`SELECT 1 FROM routing_session_pins WHERE router_id = ${routerId}`).toHaveLength(0);
  });

  test("a pending lease stamps the conversation's recent rows behind its depth fence", async () => {
    const { organizationId, userId, routerId } = await seedRouter();
    const [first, second] = [hash(newId("p")), hash(newId("p"))];
    for (const prefixHash of [first, second]) {
      await recordPrefixState(writer, {
        organization_id: organizationId,
        router_id: routerId,
        received_at: new Date().toISOString(),
        zdr: false,
        prefix_entry: entry(prefixHash, { lease_depth: 4 }),
        touched_prefix_hash: null,
      }, never);
    }
    const lease = { model: "a/next", reasoning_effort: "low", turns: 3, reason: "r", output_text: "t" };
    const stamp = (depth: number, pending: typeof lease | null) =>
      recordPendingLease(writer, { router_id: routerId, conversation_id: "hconv_1", decided_at_depth: depth, pending_lease: pending });

    expect(await stamp(3, lease)).toBe(0);
    expect(await stamp(5, lease)).toBe(2);
    expect(await row(first)).toMatchObject({ pending_lease_model: "a/next", pending_lease_decided_at_depth: 5 });
    expect(await stamp(6, null)).toBe(2);
    expect((await row(second))!.pending_lease_model).toBeNull();

    // A Link grant that saves no history is ZDR: the lease keeps no text.
    const appId = newId("lapp");
    const grantId = newId("lgr");
    await admin`INSERT INTO link_apps (id, name, redirect_uris) VALUES (${appId}, 'App', '[]'::jsonb)`;
    await admin`
      INSERT INTO link_grants (id, app_id, user_id, organization_id, credential_ids, save_history)
      VALUES (${grantId}, ${appId}, ${userId}, ${organizationId}, '[]'::jsonb, false)
    `;
    const grantHash = hash(newId("p"));
    await recordPrefixState(writer, {
      organization_id: organizationId,
      router_id: grantId,
      received_at: new Date().toISOString(),
      zdr: false,
      prefix_entry: entry(grantHash),
      touched_prefix_hash: null,
    }, never);
    expect(await recordPendingLease(writer, {
      router_id: grantId, conversation_id: "hconv_1", decided_at_depth: 2, pending_lease: lease,
    })).toBe(1);
    const [scrubbed] = await admin`
      SELECT pending_lease_model, pending_lease_reason, pending_lease_output_text
      FROM routing_prefix_entries WHERE prefix_hash = ${grantHash}
    `;
    expect(scrubbed).toEqual({ pending_lease_model: "a/next", pending_lease_reason: null, pending_lease_output_text: null });
  });

  test("session pins: last write wins, idle pins expire, serving refreshes daily", async () => {
    const { routerId } = await seedRouter();
    const key = { routerId, pinKey: "hconv_main" };
    await expect(upsertSessionPin(writer, { routerId: newId("rtr"), pinKey: "k", model: "a/b", reasoningEffort: "high" }))
      .rejects.toThrow("Unknown router");
    expect(await lookupSessionPin(writer, key)).toBeNull();

    await upsertSessionPin(writer, { ...key, model: "a/one", reasoningEffort: "high" });
    await upsertSessionPin(writer, { ...key, model: "a/two", reasoningEffort: "low" });
    expect(await lookupSessionPin(writer, key)).toEqual({ model: "a/two", reasoningEffort: "low" });

    await admin`UPDATE routing_session_pins SET updated_at = now() - interval '2 days' WHERE router_id = ${routerId}`;
    expect(await lookupSessionPin(writer, key)).not.toBeNull();
    const [refreshed] = await admin`
      SELECT updated_at > now() - interval '1 minute' AS fresh FROM routing_session_pins WHERE router_id = ${routerId}
    `;
    expect(refreshed.fresh).toBe(true);

    await admin`UPDATE routing_session_pins SET updated_at = now() - interval '31 days' WHERE router_id = ${routerId}`;
    expect(await lookupSessionPin(writer, key)).toBeNull();
  });
});
