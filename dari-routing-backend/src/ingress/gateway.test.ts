import type { SQL } from "bun";
import { afterAll, beforeAll, expect, test } from "bun:test";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import type { RoutingDb } from "../db/client";
import { newId } from "../db/ids";
import { adminSql, describeWithDatabase, seedOrganization, writerSql } from "../db/test_support";
import type { RoutingIngest } from "../platform/hosted_ingest";
import { filesystemObjectStore } from "../storage/object_store";
import { recordConversationTitle } from "../store/conversation_titles";
import { recordRoutingRequest } from "../store/routing_requests";
import { handleGatewayAccounts, handleGatewayRequests, handleGatewayRouter, handleGatewaySubscriptions } from "./gateway";
import { credentialCipher } from "../credentials/cipher";

function put(key: string, body: unknown) {
  return new Request("https://routing.dari.dev/v1/gateway/subscriptions", {
    method: "PUT", headers: { Authorization: `Bearer ${key}` }, body: JSON.stringify(body),
  });
}

function post(key: string, body: unknown) {
  return new Request("https://routing.dari.dev/v1/gateway/requests", {
    method: "POST", headers: { Authorization: `Bearer ${key}` }, body: JSON.stringify(body),
  });
}

const plan = (localId: string, extra: Record<string, unknown> = {}) => ({
  local_id: localId,
  provider: "anthropic_claude_code",
  label: "Work",
  account_email: "me@example.test",
  plan: "Max",
  connected_at: "2026-11-20T10:00:00Z",
  model_holds: { "anthropic/claude-fable": { until: "2099-01-01T00:00:00+00:00", reason: "usage_limit" } },
  usage: { usage_utilization: "0.4200", usage_resets_at: "2099-01-01T00:00:00+00:00", usage_windows: "[]" },
  ...extra,
});

const cipher = () => credentialCipher({ CREDENTIALS_CIPHER_BACKEND: "insecure" });

describeWithDatabase("gateway sync", () => {
  let admin: SQL;
  let writer: SQL;
  let db: RoutingDb;
  let root: string;
  let ingest: RoutingIngest;
  beforeAll(async () => {
    admin = adminSql();
    writer = await writerSql();
    db = { run: (use) => use(writer), close: async () => {} };
    root = await mkdtemp(join(tmpdir(), "gateway-sync-"));
    const blobs = { store: filesystemObjectStore(root), bucket: "routing-logs" };
    ingest = {
      recordUsage: async () => { throw new Error("unused"); },
      recordRequest: (payload) => recordRoutingRequest(db, blobs, payload, 0),
      eligibleTitle: async () => null,
      recordTitle: (id, title) => recordConversationTitle(db, id, title),
    };
  });
  afterAll(async () => {
    await admin.close();
    await writer.close();
    await rm(root, { recursive: true, force: true });
  });

  async function issueKey(organizationId: string, userId: string, forUser: string | null = userId) {
    const apiKeyId = newId("oak");
    const key = `dak_${apiKeyId}`;
    const hash = new Bun.CryptoHasher("sha256").update(key, "utf8").digest("hex");
    await admin`
      INSERT INTO organization_api_keys (id, organization_id, label, key_prefix, key_hash, key_kind, key_type, created_by_user_id, created_for_user_id)
      VALUES (${apiKeyId}, ${organizationId}, 'Key', ${apiKeyId}, ${hash}, 'MANUAL', 'routing', ${userId}, ${forUser})
    `;
    return { key, apiKeyId };
  }

  test("replaces the user's snapshot for one gateway and refuses hosted-only plans", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    const { key } = await issueKey(organizationId, userId);
    const gateway = { gateway_id: crypto.randomUUID(), gateway_name: "Laptop" };

    const first = await handleGatewaySubscriptions(put(key, { ...gateway, subscriptions: [plan("a"), plan("b")] }), () => db, cipher);
    expect(first.status).toBe(200);
    const firstIds = (await first.json()).subscriptions;
    expect(firstIds.map((row: { local_id: string }) => row.local_id)).toEqual(["a", "b"]);

    const second = await handleGatewaySubscriptions(
      put(key, { ...gateway, gateway_name: "Desk", subscriptions: [plan("a", { plan: "Pro" })] }),
      () => db,
      cipher,
    );
    expect((await second.json()).subscriptions).toEqual([firstIds[0]]);
    const rows = await admin`SELECT local_id, gateway_name, plan, owner_user_id, usage, model_holds FROM local_subscriptions WHERE gateway_id = ${gateway.gateway_id}`;
    expect(rows).toEqual([
      expect.objectContaining({ local_id: "a", gateway_name: "Desk", plan: "Pro", owner_user_id: userId }),
    ]);
    expect(rows[0].usage.usage_utilization).toBe("0.4200");

    const unknown = await handleGatewaySubscriptions(put(key, { ...gateway, subscriptions: [plan("c", { provider: "openai_api" })] }), () => db, cipher);
    expect(unknown.status).toBe(400);

    const other = await seedOrganization(admin);
    const otherKey = await issueKey(other.organizationId, other.userId);
    const taken = await handleGatewaySubscriptions(put(otherKey.key, { ...gateway, subscriptions: [] }), () => db, cipher);
    expect(taken.status).toBe(409);

    // The same user, now syncing as another organization, moves the gateway's plans there.
    const newOrganization = newId("org");
    await admin`INSERT INTO organizations (id, name, slug, created_by_user_id) VALUES (${newOrganization}, 'New Org', ${newOrganization}, ${userId})`;
    await admin`INSERT INTO organization_memberships (organization_id, user_id, role) VALUES (${newOrganization}, ${userId}, 'OWNER')`;
    const newKey = await issueKey(newOrganization, userId);
    const moved = await handleGatewaySubscriptions(put(newKey.key, { ...gateway, subscriptions: [plan("a")] }), () => db, cipher);
    expect(moved.status).toBe(200);
    expect(await admin`SELECT organization_id FROM local_subscriptions WHERE gateway_id = ${gateway.gateway_id}`)
      .toEqual([{ organization_id: newOrganization }]);
  });

  test("refuses keys that act for no user", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    const { key } = await issueKey(organizationId, userId, null);
    const response = await handleGatewaySubscriptions(put(key, { gateway_id: "g", gateway_name: "G", subscriptions: [] }), () => db, cipher);
    expect(response.status).toBe(403);
    expect((await handleGatewaySubscriptions(put("dak_unknown", {}), () => db, cipher)).status).toBe(401);
  });

  test("stores requests as the key's organization, key, and user, once", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    const { key, apiKeyId } = await issueKey(organizationId, userId);
    const routerId = newId("rtr");
    await admin`
      INSERT INTO model_routers (id, organization_id, name, provider_names, created_by_user_id, is_default)
      VALUES (${routerId}, ${organizationId}, 'Router', '[]', ${userId}, true)
    `;
    const requestId = crypto.randomUUID();
    const row = {
      request_id: requestId,
      organization_id: "org_forged",
      router_id: routerId,
      api_key_id: null,
      attributed_user_id: null,
      source_protocol: "anthropic_messages",
      request_kind: "user_message",
      conversation_id: "conv-local",
      received_at: "2026-11-23T10:00:00.000Z",
      stream: false,
      zdr: false,
      status: "completed",
      message_count: 1,
      has_tools: false,
      instructions_present: false,
      selected_model: "anthropic/claude-sonnet",
      provider_key_source: "subscription",
    };
    const foreignRouter = { ...row, request_id: crypto.randomUUID(), router_id: newId("rtr") };
    // The gateway serves the user's default router as `default`.
    const onDefault = { ...row, request_id: crypto.randomUUID(), router_id: "default" };
    const body = { gateway_id: "g", requests: [{ row, title: "Fix the build" }, { row: foreignRouter }, { row: onDefault }] };

    const response = await handleGatewayRequests(post(key, body), () => db, ingest);
    expect(response.status).toBe(200);
    const result = await response.json();
    expect(result.stored).toEqual([requestId, onDefault.request_id]);
    const [aliased] = await admin`SELECT router_id FROM routing_requests WHERE request_id = ${onDefault.request_id}`;
    expect(aliased.router_id).toBe(routerId);
    expect(result.rejected).toEqual([{ request_id: foreignRouter.request_id, error: expect.any(String) }]);
    await handleGatewayRequests(post(key, body), () => db, ingest);

    const stored = await admin`
      SELECT organization_id, api_key_id, attributed_user_id, conversation_title FROM routing_requests WHERE request_id = ${requestId}
    `;
    expect(stored).toEqual([
      { organization_id: organizationId, api_key_id: apiKeyId, attributed_user_id: userId, conversation_title: "Fix the build" },
    ]);
    const other = await seedOrganization(admin);
    const otherKey = await issueKey(other.organizationId, other.userId);
    const replayed = await handleGatewayRequests(
      post(otherKey.key, { gateway_id: "g", requests: [{ row, title: "Hijacked" }] }),
      () => db,
      ingest,
    );
    expect((await replayed.json()).rejected).toEqual([{ request_id: requestId, error: expect.any(String) }]);
    const [kept] = await admin`SELECT conversation_title FROM routing_requests WHERE request_id = ${requestId}`;
    expect(kept.conversation_title).toBe("Fix the build");
    const tooMany = await handleGatewayRequests(post(key, { gateway_id: "g", requests: Array(17).fill({ row }) }), () => db, ingest);
    expect(tooMany.status).toBe(400);
  });

  test("keeps a zero data retention router's synced requests content-free", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    const { key } = await issueKey(organizationId, userId);
    const routerId = newId("rtr");
    await admin`
      INSERT INTO model_routers (id, organization_id, name, provider_names, created_by_user_id, zdr)
      VALUES (${routerId}, ${organizationId}, 'ZDR Router', '[]', ${userId}, true)
    `;
    const requestId = crypto.randomUUID();
    // A connected gateway does not know the router is ZDR and sends content.
    const row = {
      request_id: requestId, organization_id: organizationId, router_id: routerId, api_key_id: null,
      attributed_user_id: null, source_protocol: "anthropic_messages", request_kind: "user_message",
      received_at: "2026-11-23T10:00:00.000Z", stream: false, zdr: false, status: "completed",
      message_count: 1, has_tools: false, selected_model: "anthropic/claude-sonnet",
      client_request_json: "{\"secret\":true}", client_request_format: "interaction_request_v1",
      client_response_json: "{\"secret\":true}",
    };
    const response = await handleGatewayRequests(post(key, { gateway_id: "g", requests: [{ row }] }), () => db, ingest);
    expect((await response.json()).stored).toEqual([requestId]);
    const [stored] = await admin`
      SELECT zdr, request_blob_key, response_blob_key FROM routing_requests WHERE request_id = ${requestId}
    `;
    expect(stored).toEqual({ zdr: true, request_blob_key: null, response_blob_key: null });
  });

  test("lists the user's accounts on hosted Dari, never a token or another computer's plan", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    const { key } = await issueKey(organizationId, userId);
    // The same account may be on any number of the user's computers, so their
    // plans are not listed.
    const desk = { gateway_id: crypto.randomUUID(), gateway_name: "Desk" };
    const deskPlan = plan("gpt", { provider: "openai_codex", account_id: "acct_desk", account_email: "gpt@example.test" });
    await handleGatewaySubscriptions(put(key, { ...desk, subscriptions: [deskPlan] }), () => db, cipher);

    // A hosted plan of the user, and another user's, which is never listed.
    const sealed = (fields: Record<string, unknown>) => Buffer.from(JSON.stringify({ ...fields, version: 1 })).toString("base64");
    const hostedBundle = {
      access_token: "hosted-access-secret", refresh_token: "hosted-refresh-secret", expires_at: 4102444800,
      provider: "openai_codex", account_id: "acct_hosted",
    };
    await admin`
      INSERT INTO organization_credentials (
        id, owner_user_id, scope, name, provider, oauth_provider, credential_kind, ciphertext, kms_key_name,
        value_fingerprint, created_by_user_id, updated_by_user_id, safe_metadata
      ) VALUES (
        ${newId("cred")}, ${userId}, 'user', 'OPENAI_CODEX_OAUTH_TOKEN', NULL, 'openai_codex', 'oauth',
        ${sealed(hostedBundle)}, 'test-kms://local', 'f', ${userId}, ${userId}, ${JSON.stringify({ account_email: "hosted@example.test" })}::jsonb
      )
    `;
    // A hosted plan that cannot be decrypted still counts, by its email.
    await admin`
      INSERT INTO organization_credentials (
        id, owner_user_id, scope, name, provider, oauth_provider, credential_kind, ciphertext, kms_key_name,
        value_fingerprint, created_by_user_id, updated_by_user_id, safe_metadata
      ) VALUES (
        ${newId("cred")}, ${userId}, 'user', 'OPENAI_CODEX_OAUTH_TOKEN_2', NULL, 'openai_codex', 'oauth',
        'not-a-sealed-bundle', 'test-kms://local', 'f', ${userId}, ${userId}, ${JSON.stringify({ account_email: "broken@example.test" })}::jsonb
      )
    `;
    const stranger = await seedOrganization(admin);
    await admin`
      INSERT INTO organization_credentials (
        id, owner_user_id, scope, name, provider, oauth_provider, credential_kind, ciphertext, kms_key_name,
        value_fingerprint, created_by_user_id, updated_by_user_id, safe_metadata
      ) VALUES (
        ${newId("cred")}, ${stranger.userId}, 'user', 'OPENAI_CODEX_OAUTH_TOKEN', NULL, 'openai_codex', 'oauth',
        ${sealed({ ...hostedBundle, account_id: "acct_stranger" })}, 'test-kms://local', 'f', ${stranger.userId}, ${stranger.userId}, '{}'::jsonb
      )
    `;

    const response = await handleGatewayAccounts(
      new Request("https://routing.dari.dev/v1/gateway/accounts", { headers: { Authorization: `Bearer ${key}` } }),
      () => db,
      cipher,
    );
    expect(response.status).toBe(200);
    const text = await response.text();
    expect(JSON.parse(text).accounts).toEqual([
      { provider: "openai_codex", account_id: "acct_hosted", account_email: "hosted@example.test", where: "dari", name: "OPENAI_CODEX_OAUTH_TOKEN", gateway_name: null },
      { provider: "openai_codex", account_id: null, account_email: "broken@example.test", where: "dari", name: "OPENAI_CODEX_OAUTH_TOKEN_2", gateway_name: null },
    ]);
    expect(text).not.toContain("secret");

    // A computer's plan connected before Dari's plan of the same account id
    // is named for the gateway to drop. One connected later (a move off Dari
    // in flight), or matching only by email, stays.
    const laptop = { gateway_id: crypto.randomUUID(), gateway_name: "Laptop" };
    const synced = await handleGatewaySubscriptions(put(key, { ...laptop, subscriptions: [
      plan("older", { provider: "openai_codex", account_id: "acct_hosted", account_email: "other@example.test" }),
      plan("newer", { provider: "openai_codex", account_id: "acct_hosted", connected_at: "2099-01-01T00:00:00Z" }),
      plan("email-only", { provider: "openai_codex", account_id: null, account_email: "broken@example.test" }),
      plan("own", { provider: "openai_codex", account_id: "acct_laptop", account_email: "hosted@example.test" }),
    ] }), () => db, cipher);
    expect(synced.status).toBe(200);
    expect((await synced.json()).on_dari).toEqual(["older"]);
  });
  test("serves a router's every enabled model with its thinking levels and sources", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    const { key } = await issueKey(organizationId, userId);
    const seedRouter = async (orgId: string, owner: string, isDefault: boolean) => {
      const id = newId("rtr");
      await admin`
        INSERT INTO model_routers (id, organization_id, name, is_default, provider_names, created_by_user_id,
          model_thinking_levels, reset_min_hours, native_compaction, zdr, session_pinning, primary_retries,
          role_models, role_prompts)
        VALUES (${id}, ${orgId}, 'Router', ${isDefault}, '["openai","anthropic"]'::jsonb, ${owner},
          ${JSON.stringify({ "openai/gpt-5.5": ["low", "high"] })}::jsonb, 6, true, true, true, 0,
          ${JSON.stringify({ subagent: "openai/gpt-5.5" })}::jsonb, ${JSON.stringify({ main: "Delegate." })}::jsonb)
      `;
      const rows: Array<[string, string, string[]]> = [
        ["openai/gpt-5.5", "openai", ["plan", "managed"]],
        ["anthropic/claude-opus-4.8", "anthropic", ["key"]],
      ];
      for (const [index, [model, provider, sources]] of rows.entries()) {
        await admin`
          INSERT INTO model_router_enabled_models (router_id, model_id, row_index, provider, fast_mode, sources)
          VALUES (${id}, ${model}, ${index}, ${provider}, false, ${JSON.stringify(sources)}::jsonb)
        `;
      }
      return id;
    };
    const routerId = await seedRouter(organizationId, userId, true);
    const read = (path: string, id: string | null) => handleGatewayRouter(
      new Request(`https://routing.dari.dev${path}`, { headers: { Authorization: `Bearer ${key}` } }),
      id,
      () => db,
    );
    const expected = {
      models: [
        { id: "openai/gpt-5.5", thinking: ["low", "high"], sources: ["plan", "managed"] },
        { id: "anthropic/claude-opus-4.8", thinking: null, sources: ["key"] },
      ],
      reset_min_hours: 6,
      native_compaction: true,
      zdr: true,
      session_pinning: true,
      retries: 0,
      role_models: { subagent: "openai/gpt-5.5" },
      role_prompts: { main: "Delegate." },
      custom_rules: false,
    };
    const named = await read(`/v1/gateway/routers/${routerId}`, routerId);
    expect(named.status).toBe(200);
    expect(await named.json()).toEqual(expected);
    expect(await (await read("/v1/gateway/router", null)).json()).toEqual(expected);

    const stranger = await seedOrganization(admin);
    const foreign = await seedRouter(stranger.organizationId, stranger.userId, false);
    expect((await read(`/v1/gateway/routers/${foreign}`, foreign)).status).toBe(404);
    expect((await read("/v1/gateway/routers/rtr_missing", "rtr_missing")).status).toBe(404);
  });
});
