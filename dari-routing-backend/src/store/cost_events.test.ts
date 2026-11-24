import type { SQL } from "bun";
import { afterAll, beforeAll, expect, test } from "bun:test";

import type { RoutingDb } from "../db/client";
import { adminSql, describeWithDatabase, seedOrganization, writerSql } from "../db/test_support";
import { recordRoutingUsage } from "./cost_events";

describeWithDatabase("routing usage cost events", () => {
  let admin: SQL;
  let writer: SQL;
  let db: RoutingDb;
  beforeAll(async () => {
    admin = adminSql();
    writer = await writerSql();
    db = { run: (use) => use(writer), close: async () => {} };
  });
  afterAll(async () => {
    await admin.close();
    await writer.close();
  });

  const usage = (organizationId: string, providerRequestId: string) => ({
    organization_id: organizationId,
    router_id: "rtr_managed",
    provider: "openai",
    model: "openai/gpt-4.1-mini",
    provider_request_id: providerRequestId,
    input_tokens: 10,
    cached_input_tokens: 2,
    output_tokens: 5,
    usage_estimated: false,
    input_cost_usd: "0.00001",
    cached_input_cost_usd: null,
    output_cost_usd: "0.00002",
    total_cost_usd: "0.00003",
    started_at: "2026-11-23T10:00:00.000Z",
    ended_at: "2026-11-23T10:00:01.000Z",
  });

  test("each organization is billed once per provider request", async () => {
    const first = await seedOrganization(admin);
    const second = await seedOrganization(admin);
    const providerRequestId = `resp_${crypto.randomUUID()}`;

    const id = await recordRoutingUsage(db, usage(first.organizationId, providerRequestId));
    expect(await recordRoutingUsage(db, usage(first.organizationId, providerRequestId))).toBe(id);
    expect(await recordRoutingUsage(db, usage(second.organizationId, providerRequestId))).not.toBe(id);

    const events = await admin`
      SELECT organization_id, event_kind, managed, total_cost_usd, metadata_json FROM cost_events
      WHERE provider_request_id = ${providerRequestId} ORDER BY organization_id = ${first.organizationId} DESC
    `;
    expect(events).toHaveLength(2);
    expect(events[0]).toEqual({
      organization_id: first.organizationId,
      event_kind: "llm_call",
      managed: true,
      total_cost_usd: "0.0000300000",
      metadata_json: {
        source: "routing_api",
        router_id: "rtr_managed",
        requested_model: "dari/routing",
        selected_model: "openai/gpt-4.1-mini",
        usage_estimated: false,
      },
    });
  });
});
