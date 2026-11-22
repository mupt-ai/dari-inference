import type { SQL } from "bun";
import { afterAll, beforeAll, expect, test } from "bun:test";

import { newId } from "../db/ids";
import { adminSql, describeWithDatabase, seedOrganization, writerSql } from "../db/test_support";
import { autoroutingAllowed, creditExhausted } from "./billing";

describeWithDatabase("billing", () => {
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

  const grant = (organizationId: string, amount: string, extra: { expires_in?: string; deleted?: boolean } = {}) => admin`
    INSERT INTO organization_credit_grants (id, organization_id, amount_usd, grant_kind, expires_at, deleted_at)
    VALUES (${newId("ocg")}, ${organizationId}, ${amount}::numeric, 'test',
      now() + ${extra.expires_in ?? null}::interval, CASE WHEN ${extra.deleted ?? false} THEN now() END)
  `;
  const spend = (organizationId: string, amount: string, managed = true) => admin`
    INSERT INTO cost_events (id, organization_id, event_kind, provider, managed, total_cost_usd)
    VALUES (${newId("ce")}, ${organizationId}, 'llm_call', 'anthropic', ${managed}, ${amount}::numeric)
  `;

  test("credit is exhausted once managed spend reaches the live grants, to the last fraction of a cent", async () => {
    const { organizationId } = await seedOrganization(admin);
    expect(await creditExhausted(writer, organizationId)).toBe(true);

    await grant(organizationId, "0.3");
    await grant(organizationId, "100", { expires_in: "-1 second" });
    await grant(organizationId, "100", { deleted: true });
    await spend(organizationId, "0.1");
    await spend(organizationId, "0.1999999999");
    await spend(organizationId, "50", false);
    expect(await creditExhausted(writer, organizationId)).toBe(false);

    await spend(organizationId, "0.0000000001");
    expect(await creditExhausted(writer, organizationId)).toBe(true);

    await grant(organizationId, "1", { expires_in: "1 day" });
    expect(await creditExhausted(writer, organizationId)).toBe(false);
  });

  test("the managed spend sum is served by the partial index", async () => {
    const plan = await admin.begin(async (tx) => {
      await tx`SET LOCAL enable_seqscan = off`;
      return await tx`EXPLAIN SELECT coalesce(sum(total_cost_usd), 0) FROM cost_events WHERE organization_id = 'org_x' AND managed`;
    });
    expect(JSON.stringify(plan)).toContain("ix_cost_events_organization_id_managed_cost");
  });

  test("autorouting needs a live Stripe Pro subscription on a live organization", async () => {
    const { organizationId } = await seedOrganization(admin);
    const subscribe = (status: string, extra: { provider?: string; deleted?: boolean } = {}) => admin`
      INSERT INTO organization_billing_subscriptions (id, organization_id, provider, provider_subscription_id, status, deleted_at)
      VALUES (${newId("obs")}, ${organizationId}, ${extra.provider ?? "stripe"}, ${newId("sub")}, ${status},
        CASE WHEN ${extra.deleted ?? false} THEN now() END)
    `;
    expect(await autoroutingAllowed(writer, organizationId)).toBe(false);
    await subscribe("canceled");
    await subscribe("active", { deleted: true });
    await subscribe("active", { provider: "manual" });
    expect(await autoroutingAllowed(writer, organizationId)).toBe(false);

    await subscribe("past_due");
    expect(await autoroutingAllowed(writer, organizationId)).toBe(true);
    expect(await autoroutingAllowed(writer, "org_missing")).toBe(false);

    await admin`UPDATE organizations SET deleted_at = now() WHERE id = ${organizationId}`;
    expect(await autoroutingAllowed(writer, organizationId)).toBe(false);
  });
});
