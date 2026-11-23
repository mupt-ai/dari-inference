import type { SQL } from "bun";
import { afterAll, beforeAll, expect, test } from "bun:test";
import { HttpError } from "@mupt-ai/dari-gateway/http/errors";

import type { RoutingDb } from "../db/client";
import { newId } from "../db/ids";
import { adminSql, describeWithDatabase, seedOrganization, writerSql } from "../db/test_support";
import { authorizeAutoRouterFromDb } from "./auto_router";

describeWithDatabase("auto router authorization", () => {
  let admin: SQL;
  let writer: SQL;
  let authorize: ReturnType<typeof authorizeAutoRouterFromDb>;
  beforeAll(async () => {
    admin = adminSql();
    writer = await writerSql();
    const db: RoutingDb = { run: (use) => use(writer), close: async () => {} };
    authorize = authorizeAutoRouterFromDb(() => db);
  });
  afterAll(async () => {
    await admin.close();
    await writer.close();
  });

  const issueKey = async (organizationId: string, userId: string, keyType: string) => {
    const id = newId("oak");
    const plaintext = `dak_${id}`;
    const hash = new Bun.CryptoHasher("sha256").update(plaintext, "utf8").digest("hex");
    await admin`
      INSERT INTO organization_api_keys (id, organization_id, label, key_prefix, key_hash, key_kind, key_type, created_by_user_id)
      VALUES (${id}, ${organizationId}, 'Test', ${id}, ${hash}, 'MANUAL', ${keyType}, ${userId})
    `;
    return plaintext;
  };

  test("a routing key reads its organization's plan and credit", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    const key = await issueKey(organizationId, userId, "routing");

    expect(await authorize(key)).toEqual({
      organization_id: organizationId,
      autorouting_enabled: false,
      credit_exhausted: true,
    });

    await admin`
      INSERT INTO organization_credit_grants (id, organization_id, amount_usd, grant_kind)
      VALUES (${newId("ocg")}, ${organizationId}, 5, 'test')
    `;
    await admin`
      INSERT INTO organization_billing_subscriptions (id, organization_id, provider, provider_subscription_id, status)
      VALUES (${newId("obs")}, ${organizationId}, 'stripe', ${newId("sub")}, 'active')
    `;
    expect(await authorize(key)).toEqual({
      organization_id: organizationId,
      autorouting_enabled: true,
      credit_exhausted: false,
    });
  });

  test("a management key is accepted too", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    const key = await issueKey(organizationId, userId, "management");
    expect((await authorize(key)).organization_id).toBe(organizationId);
  });

  test("an unknown key is a 401", async () => {
    const error = await authorize("dak_unknown").catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(HttpError);
    expect((error as HttpError).status).toBe(401);
  });
});
