import type { SQL } from "bun";
import { afterAll, beforeAll, expect, test } from "bun:test";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import type { RoutingDb } from "../db/client";
import { newId } from "../db/ids";
import { adminSql, describeWithDatabase, seedOrganization, writerSql } from "../db/test_support";
import { initPostHog, shutdownPostHog, type PostHogClient } from "../observability/posthog";
import type { RoutingIngest } from "../platform/hosted_ingest";
import { filesystemObjectStore } from "../storage/object_store";
import { recordConversationTitle } from "../store/conversation_titles";
import { recordGatewayDecision, recordRoutingRequest } from "../store/routing_requests";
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
      recordPrivateRequest: async () => { throw new Error("unused"); },
      recordGatewayDecision: (args) => recordGatewayDecision(db, blobs, args),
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

  test("answers an older gateway's plan report with nothing to drop", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    const { key } = await issueKey(organizationId, userId);
    const gateway = { gateway_id: crypto.randomUUID(), gateway_name: "Laptop" };
    const response = await handleGatewaySubscriptions(put(key, { ...gateway, subscriptions: [plan("a"), plan("b")] }), () => db, cipher);
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ subscriptions: [], on_dari: [] });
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
    const events: Array<Parameters<PostHogClient["capture"]>[0]> = [];
    initPostHog({ POSTHOG_API_KEY: "phc_test" }, () => ({ capture: (event) => { events.push(event); }, async _shutdown() {} }));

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
    // Each stored request reaches analytics once, as its user; a retry or a refused row does not.
    await shutdownPostHog();
    expect(events.map((event) => [event.event, event.distinctId, event.properties?.request_id, event.properties?.organization_id]))
      .toEqual([
        ["router.request_completed", userId, requestId, organizationId],
        ["router.request_completed", userId, onDefault.request_id, organizationId],
      ]);
    const tooMany = await handleGatewayRequests(post(key, { gateway_id: "g", requests: Array(17).fill({ row }) }), () => db, ingest);
    expect(tooMany.status).toBe(400);
  });

  test("joins a gateway's routing decision to the row of a request hosted Dari served", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    const { key } = await issueKey(organizationId, userId);
    const routerId = newId("rtr");
    await admin`
      INSERT INTO model_routers (id, organization_id, name, provider_names, created_by_user_id)
      VALUES (${routerId}, ${organizationId}, 'Router', '[]', ${userId})
    `;
    const hostedRequestId = crypto.randomUUID();
    const base = {
      organization_id: organizationId, router_id: routerId, api_key_id: null, attributed_user_id: null,
      source_protocol: "anthropic_messages", request_kind: "user_message", received_at: new Date().toISOString(),
      stream: false, zdr: false, status: "completed", message_count: 1, has_tools: false,
      selected_model: "anthropic/claude-opus", selected_provider: "anthropic",
    };
    // The gateway's own row: its selector chose, and it handed hosted the model.
    const local = {
      ...base,
      request_id: crypto.randomUUID(),
      selected_provider: "dari",
      selector_latency_ms: 420,
      selector: {
        selector_model: "grpo-policy", candidate_models: [], evals: [], previous_model: null,
        reason: "Hard refactor", output_text: "{\"thinking\":\"Needs the big model.\"}",
      },
      decision_details: { strategy: "dari", decision_source: "selector", provider_attempts: [{ provider: "dari" }] },
    };
    const entry = { row: local, hosted_request_id: hostedRequestId };

    // Before hosted has logged its request, the decision waits.
    const early = await handleGatewayRequests(post(key, { gateway_id: "g", requests: [entry] }), () => db, ingest);
    expect(await early.json()).toEqual({ stored: [], pending: [hostedRequestId], rejected: [] });

    await recordRoutingRequest(db, { store: filesystemObjectStore(root), bucket: "routing-logs" }, {
      ...base,
      request_id: hostedRequestId,
      decision_details: { strategy: "dari", decision_source: "explicit_model", provider_attempts: [{ provider: "anthropic" }] },
    }, 0);
    const joined = await handleGatewayRequests(post(key, { gateway_id: "g", requests: [entry] }), () => db, ingest);
    expect(await joined.json()).toEqual({ stored: [hostedRequestId], pending: [], rejected: [] });

    const rows = await admin`
      SELECT selected_provider, selector_reason, selector_latency_ms, selector_output_blob_key,
             decision_details ->> 'decision_source' AS decision_source,
             decision_details -> 'provider_attempts' -> 0 ->> 'provider' AS attempt_provider
      FROM routing_requests WHERE request_id IN (${hostedRequestId}, ${local.request_id})
    `;
    // One row, hosted's: what it served, with the gateway's decision.
    expect(rows).toEqual([{
      selected_provider: "anthropic",
      selector_reason: "Hard refactor",
      selector_latency_ms: "420",
      selector_output_blob_key: expect.stringContaining("selector_output.json"),
      decision_source: "selector",
      attempt_provider: "anthropic",
    }]);

    // Another organization's key cannot write a decision onto the row.
    const other = await seedOrganization(admin);
    const otherKey = await issueKey(other.organizationId, other.userId);
    const foreign = await handleGatewayRequests(post(otherKey.key, { gateway_id: "g", requests: [entry] }), () => db, ingest);
    expect((await foreign.json()).rejected).toEqual([{ request_id: hostedRequestId, error: expect.any(String) }]);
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

  test("lists the user's accounts on hosted Dari, with when each was connected and never a token", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    const { key } = await issueKey(organizationId, userId);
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
      { provider: "openai_codex", account_id: "acct_hosted", account_email: "hosted@example.test", where: "dari", name: "OPENAI_CODEX_OAUTH_TOKEN", gateway_name: null, connected_at: expect.any(String) },
      { provider: "openai_codex", account_id: null, account_email: "broken@example.test", where: "dari", name: "OPENAI_CODEX_OAUTH_TOKEN_2", gateway_name: null, connected_at: expect.any(String) },
    ]);
    expect(text).not.toContain("secret");

    // An older gateway's plan connected before Dari's plan of the same account
    // id is named for it to drop. One connected later (a move off Dari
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
