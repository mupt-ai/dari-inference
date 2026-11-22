import type { SQL } from "bun";
import { afterAll, beforeAll, expect, test } from "bun:test";

import { newId } from "../db/ids";
import { adminSql, describeWithDatabase, seedOrganization, writerSql } from "../db/test_support";
import { authenticateApiKey } from "./api_keys";

describeWithDatabase("API key authentication", () => {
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

  async function issueKey(
    organizationId: string,
    createdBy: string,
    columns: Partial<{
      key_type: string;
      created_for_user_id: string;
      attributed_to_user_id: string;
      revoked: boolean;
      expires_in: string;
      last_used_ago: string;
    }> = {},
  ): Promise<{ plaintext: string; id: string }> {
    const id = newId("oak");
    const plaintext = `dari_${id}`;
    const hash = new Bun.CryptoHasher("sha256").update(plaintext).digest("hex");
    await admin`
      INSERT INTO organization_api_keys (
        id, organization_id, label, key_prefix, key_hash, key_kind, key_type,
        created_by_user_id, created_for_user_id, attributed_to_user_id,
        revoked_at, expires_at, last_used_at
      ) VALUES (
        ${id}, ${organizationId}, 'Test', ${id}, ${hash}, 'MANUAL', ${columns.key_type ?? "routing"},
        ${createdBy}, ${columns.created_for_user_id ?? null}, ${columns.attributed_to_user_id ?? null},
        CASE WHEN ${columns.revoked ?? false} THEN now() END,
        now() + ${columns.expires_in ?? null}::interval,
        now() - ${columns.last_used_ago ?? null}::interval
      )
    `;
    return { plaintext, id };
  }

  const lastUsed = async (id: string) =>
    ((await admin`SELECT last_used_at FROM organization_api_keys WHERE id = ${id}`)[0] as { last_used_at: Date | null })
      .last_used_at;

  test("a live key resolves to its organization and the user it acts as", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    const key = await issueKey(organizationId, userId);

    expect(await authenticateApiKey(writer, key.plaintext, { requiredKeyType: "routing" })).toEqual({
      organizationId,
      apiKeyId: key.id,
      keyType: "routing",
      createdByUserId: userId,
      createdForUserId: null,
      attributedToUserId: null,
      userId,
      credentialUserId: null,
    });
    expect(await lastUsed(key.id)).not.toBeNull();
  });

  test("the key's own user acts and lends credentials; an attributed user only lends them", async () => {
    const { organizationId, userId: creator } = await seedOrganization(admin);
    const { userId: member } = await seedOrganization(admin);
    await admin`INSERT INTO organization_memberships (organization_id, user_id, role) VALUES (${organizationId}, ${member}, 'MEMBER')`;

    const forMember = await issueKey(organizationId, creator, { created_for_user_id: member });
    expect(await authenticateApiKey(writer, forMember.plaintext, { requiredKeyType: null })).toMatchObject({
      userId: member,
      credentialUserId: member,
    });
    const attributed = await issueKey(organizationId, creator, { attributed_to_user_id: member });
    expect(await authenticateApiKey(writer, attributed.plaintext, { requiredKeyType: null })).toMatchObject({
      userId: creator,
      credentialUserId: member,
    });
  });

  test("revoked, expired, wrong-type, other-organization, deleted-organization and unknown keys are refused", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    const revoked = await issueKey(organizationId, userId, { revoked: true });
    const expired = await issueKey(organizationId, userId, { expires_in: "-1 second" });
    const live = await issueKey(organizationId, userId, { expires_in: "1 hour" });

    expect(await authenticateApiKey(writer, revoked.plaintext, { requiredKeyType: "routing" })).toBeNull();
    expect(await authenticateApiKey(writer, expired.plaintext, { requiredKeyType: "routing" })).toBeNull();
    expect(await authenticateApiKey(writer, "dari_unknown", { requiredKeyType: "routing" })).toBeNull();
    // The default asks for a management key, as the Python does.
    expect(await authenticateApiKey(writer, live.plaintext)).toBeNull();
    expect(await authenticateApiKey(writer, live.plaintext, { requiredKeyType: "routing", organizationId: "org_other" })).toBeNull();
    expect(await authenticateApiKey(writer, live.plaintext, { requiredKeyType: "routing", organizationId })).not.toBeNull();

    await admin`UPDATE organizations SET deleted_at = now() WHERE id = ${organizationId}`;
    expect(await authenticateApiKey(writer, live.plaintext, { requiredKeyType: "routing" })).toBeNull();
  });

  test("last use is stamped at most once a minute, and not when asked not to", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    const recent = await issueKey(organizationId, userId, { last_used_ago: "10 seconds" });
    const stale = await issueKey(organizationId, userId, { last_used_ago: "2 minutes" });
    const untouched = await issueKey(organizationId, userId);
    const recentBefore = await lastUsed(recent.id);
    const staleBefore = await lastUsed(stale.id);

    await authenticateApiKey(writer, recent.plaintext, { requiredKeyType: "routing" });
    await authenticateApiKey(writer, stale.plaintext, { requiredKeyType: "routing" });
    await authenticateApiKey(writer, untouched.plaintext, { requiredKeyType: "routing", touchLastUsed: false });

    expect(await lastUsed(recent.id)).toEqual(recentBefore);
    expect((await lastUsed(stale.id))!.getTime()).toBeGreaterThan(staleBefore!.getTime());
    expect(await lastUsed(untouched.id)).toBeNull();
  });
});
