import type { SQL } from "bun";
import { afterAll, afterEach, beforeAll, expect, test } from "bun:test";

import type { RoutingDb } from "../db/client";
import { newId } from "../db/ids";
import { adminSql, describeWithDatabase, seedOrganization, writerSql } from "../db/test_support";
import { handleRequestCosts } from "./request_costs";

const originalToken = process.env.DARI_ROUTING_INTERNAL_TOKEN;
const id = "35fcb4c6-5902-40a7-adfe-e9289cab6855";

afterEach(() => {
  if (originalToken === undefined) delete process.env.DARI_ROUTING_INTERNAL_TOKEN;
  else process.env.DARI_ROUTING_INTERNAL_TOKEN = originalToken;
});

function request(body: unknown, key = "routing-key") {
  return new Request("https://routing.dari.dev/v1/request-costs", {
    method: "POST", headers: { Authorization: `Bearer ${key}` },
    body: JSON.stringify(body),
  });
}

const unreachableDb = (): RoutingDb => {
  throw new Error("The database must not be reached.");
};

test("rejects internal tokens and invalid input before any lookup", async () => {
  process.env.DARI_ROUTING_INTERNAL_TOKEN = "internal";
  expect((await handleRequestCosts(request({ request_ids: [id] }, "internal"), unreachableDb)).status).toBe(401);
  const invalidRequests = [
    { request_ids: [] },
    { request_ids: ["invalid"] },
    { request_ids: Array(1001).fill(id) },
    { request_ids: [id, id] },
  ];
  for (const body of invalidRequests) {
    const response = await handleRequestCosts(request(body), unreachableDb);
    expect(response.status).toBe(400);
  }
});

test("does not expose lookup errors", async () => {
  const failing: RoutingDb = {
    run: async () => {
      throw new Error("secret details");
    },
    close: async () => {},
  };
  const response = await handleRequestCosts(request({ request_ids: [id] }), () => failing);
  expect(response.status).toBe(503);
  expect(await response.text()).not.toContain("secret details");
});

describeWithDatabase("request costs", () => {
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

  async function issueKey(organizationId: string, userId: string): Promise<{ key: string; apiKeyId: string }> {
    const apiKeyId = newId("oak");
    const key = `dak_${apiKeyId}`;
    const hash = new Bun.CryptoHasher("sha256").update(key, "utf8").digest("hex");
    await admin`
      INSERT INTO organization_api_keys (id, organization_id, label, key_prefix, key_hash, key_kind, key_type, created_by_user_id)
      VALUES (${apiKeyId}, ${organizationId}, 'Key', ${apiKeyId}, ${hash}, 'MANUAL', 'routing', ${userId})
    `;
    return { key, apiKeyId };
  }

  const attempt = (outcome: string, cost: string | null, extra: Record<string, unknown> = {}) => ({
    provider: "openai", model: "openai/gpt-x", provider_key_source: "managed", role: "primary", attempt: 1, outcome,
    provider_input_tokens: cost === null ? 0 : 10, provider_cost_usd: cost, provider_pricing_known: cost !== null,
    usage_estimated: false, ...extra,
  });

  async function storeRequest(
    organizationId: string,
    apiKeyId: string,
    row: { status: string; attempts?: unknown[]; total?: string; pricingKnown?: boolean },
  ): Promise<string> {
    const requestId = crypto.randomUUID();
    await admin`
      INSERT INTO routing_requests (
        id, organization_id, api_key_id, request_id, stream, status, message_count, has_tools, instructions_present,
        received_at, selected_model, provider_key_source, billing_terminal_outcome, billing_provider_attempts,
        provider_total_cost_usd, provider_pricing_known
      ) VALUES (
        ${newId("rreq")}, ${organizationId}, ${apiKeyId}, ${requestId}, false, ${row.status}, 1, false, false, now(),
        'openai/gpt-x', 'managed', ${row.attempts ? "completed" : null},
        ${row.attempts ? JSON.stringify(row.attempts) : null}::jsonb, ${row.total ?? null}::numeric, ${row.pricingKnown ?? null}
      )
    `;
    return requestId;
  }

  test("prices only the key's own requests, exactly, and says when some were not found", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    const { key, apiKeyId } = await issueKey(organizationId, userId);
    const other = await issueKey(organizationId, userId);
    const summed = await storeRequest(organizationId, apiKeyId, {
      status: "completed",
      attempts: [attempt("provider_failed", null), attempt("provider_failed", "0.10"), attempt("completed", "0.2")],
    });
    const estimated = await storeRequest(organizationId, apiKeyId, {
      status: "completed",
      attempts: [attempt("completed", "0.5", { usage_estimated: true })],
    });
    const legacy = await storeRequest(organizationId, apiKeyId, { status: "completed", total: "0.00123", pricingKnown: true });
    const failedSelection = await storeRequest(organizationId, apiKeyId, { status: "selector_error" });
    const othersRequest = await storeRequest(organizationId, other.apiKeyId, { status: "completed", total: "1", pricingKnown: true });

    const response = await handleRequestCosts(
      request({ request_ids: [summed, estimated, legacy, failedSelection, othersRequest] }, key),
      () => db,
    );

    expect(response.status).toBe(200);
    expect(response.headers.get("cache-control")).toBe("no-store");
    const body = (await response.json()) as { data: Array<Record<string, unknown>>; complete: boolean };
    expect(body.complete).toBe(false);
    const costs = Object.fromEntries(body.data.map((row) => [String(row.request_id), row]));
    expect(Object.keys(costs).sort()).toEqual([summed, estimated, legacy, failedSelection].sort());
    expect(costs[summed]).toEqual({
      request_id: summed, model_cost_usd: "0.30", selected_model: "openai/gpt-x", provider_key_source: "managed",
    });
    expect(costs[estimated]).toMatchObject({ model_cost_usd: null });
    expect(costs[legacy]).toMatchObject({ model_cost_usd: "0.0012300000" });
    expect(costs[failedSelection]).toMatchObject({ model_cost_usd: null });
  });

  test("an unknown key is a 401 that says nothing more", async () => {
    const response = await handleRequestCosts(request({ request_ids: [id] }, "dak_unknown"), () => db);
    expect(response.status).toBe(401);
    expect(await response.json()).toMatchObject({ error: { code: "request_costs_unavailable" } });
  });
});
