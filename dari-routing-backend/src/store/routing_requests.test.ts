import type { SQL } from "bun";
import { afterAll, beforeAll, expect, test } from "bun:test";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import type { RoutingDb } from "../db/client";
import { newId } from "../db/ids";
import { adminSql, describeWithDatabase, seedOrganization, writerSql } from "../db/test_support";
import { filesystemObjectStore } from "../storage/object_store";
import { ReportError } from "./routing_report";
import { ImportRefused, recordImportedRequest, recordPrivateRequest, recordRoutingRequest, type RoutingBlobs } from "./routing_requests";

const hash = (seed: string) => new Bun.CryptoHasher("sha256").update(seed).digest("hex");
// A retained request whose person asked one thing.
const CLIENT_REQUEST = JSON.stringify({
  sourceProtocol: "anthropic_messages",
  items: [{ type: "message", role: "user", content: [{ type: "text", text: "fix the stripe webhook" }], contentShape: "parts" }],
  tools: [],
  generation: {},
  stream: false,
});

describeWithDatabase("routing request log", () => {
  let admin: SQL;
  let writer: SQL;
  let db: RoutingDb;
  let root: string;
  let blobs: RoutingBlobs;
  beforeAll(async () => {
    admin = adminSql();
    writer = await writerSql();
    db = { run: (use) => use(writer), close: async () => {} };
    root = await mkdtemp(join(tmpdir(), "routing-log-"));
    blobs = { store: filesystemObjectStore(root), bucket: "routing-logs" };
  });
  afterAll(async () => {
    await admin.close();
    await writer.close();
    await rm(root, { recursive: true, force: true });
  });

  async function seedRouter(zdr = false) {
    const { organizationId, userId } = await seedOrganization(admin);
    const routerId = newId("rtr");
    await admin`
      INSERT INTO model_routers (id, organization_id, name, provider_names, created_by_user_id, zdr)
      VALUES (${routerId}, ${organizationId}, 'Router', '[]', ${userId}, ${zdr})
    `;
    const apiKeyId = newId("oak");
    await admin`
      INSERT INTO organization_api_keys (id, organization_id, label, key_prefix, key_hash, key_kind, key_type, created_by_user_id)
      VALUES (${apiKeyId}, ${organizationId}, 'Key', ${apiKeyId}, ${hash(apiKeyId)}, 'MANUAL', 'routing', ${userId})
    `;
    return { organizationId, userId, routerId, apiKeyId };
  }

  /** A selector-routed, managed-key request with tool, git, and prefix facts. */
  function report(seed: { organizationId: string; routerId: string; apiKeyId: string }, overrides: Record<string, unknown> = {}) {
    return {
      request_id: crypto.randomUUID(),
      organization_id: seed.organizationId,
      router_id: seed.routerId,
      api_key_id: seed.apiKeyId,
      attributed_user_id: null,
      source_protocol: "anthropic_messages",
      request_kind: "user_message",
      received_at: "2026-11-23T10:00:00.000Z",
      completed_at: "2026-11-23T10:00:02.000Z",
      billing_terminal_outcome: "completed",
      billing_provider_attempts: [
        {
          provider: "anthropic",
          model: "anthropic/claude",
          provider_key_source: "managed",
          role: "primary",
          attempt: 1,
          outcome: "completed",
          provider_input_cost_usd: "0.1",
          provider_cache_read_cost_usd: "0",
          provider_cache_write_cost_usd: "0",
          provider_output_cost_usd: "0.2",
          provider_cost_usd: "0.3",
          provider_pricing_known: true,
        },
      ],
      stream: false,
      zdr: false,
      status: "completed",
      error_message: "Provider said something about the prompt.",
      conversation_id: "conv-1",
      agent_session_id: "session-1",
      message_count: 1,
      has_tools: false,
      selected_model: "anthropic/claude",
      selected_provider: "anthropic",
      provider_key_source: "managed",
      client_request_json: CLIENT_REQUEST,
      client_request_format: "interaction_request_v1",
      client_response_json: '{"content":[]}',
      selector: {
        selector_model: "openai/gpt-5.6-luna",
        candidate_models: [{ model: "anthropic/claude", thinking_level: "low" }],
        reason: "Cheapest capable model.",
        output_text: "anthropic/claude",
      },
      decision_details: { decision_source: "selector", selected_reasoning_effort: "high" },
      provider_call: { stop_reason: "stop", usage: { input_tokens: 10, output_tokens: 5, pricing_known: false } },
      tool_skill_events: [
        { event_type: "tool_call", capability_id: "tool:bash", observed_name: "bash", evidence_source: "model_tool_call", ordinal: 0 },
      ],
      tool_result_observations: [{ tool_call_id: "call_1", ordinal: 0 }],
      git_events: [{ kind: "opened", repository: "acme/app", number: 7, ordinal: 0 }],
      prefix_entry: {
        prefix_hash: hash(crypto.randomUUID()),
        conversation_id: "conv-1",
        model: "anthropic/claude",
        message_depth: 1,
        lease_depth: 1,
        input_tokens: 10,
        cache_read_tokens: 0,
        cache_write_tokens: 0,
        prompt_tokens: 10,
        tool_choice_fp: "auto",
        response_format_fp: "text",
      },
      ...overrides,
    };
  }

  const rowsFor = async (requestId: string) => {
    const requests = await admin`SELECT * FROM routing_requests WHERE request_id = ${requestId}`;
    const fees = await admin`SELECT * FROM cost_events WHERE provider_request_id = ${requestId} AND event_kind = 'router_fee'`;
    const id = requests[0]?.id ?? "";
    const [{ count: children }] = await admin`
      SELECT (SELECT count(*) FROM routing_tool_skill_events WHERE routing_request_id = ${id})
        + (SELECT count(*) FROM routing_tool_result_observations WHERE routing_request_id = ${id})
        + (SELECT count(*) FROM routing_git_events WHERE routing_request_id = ${id})
        + (SELECT count(*) FROM routing_request_texts WHERE routing_request_id = ${id}) AS count
    `;
    return { requests, fees, children: Number(children) };
  };

  test("a private request keeps only its fee, once, and no row", async () => {
    const seed = await seedRouter();
    const payload = report(seed);

    const fee = await recordPrivateRequest(db, payload);
    expect(fee).not.toBeNull();
    expect(await recordPrivateRequest(db, payload)).toBe(fee);
    const { requests, fees } = await rowsFor(payload.request_id);
    expect(requests).toEqual([]);
    expect(fees.map((row: { id: string }) => row.id)).toEqual([fee]);
    // One the selector did not route owes none.
    expect(await recordPrivateRequest(db, report(seed, { selector: null }))).toBeNull();
  });

  test("a report is stored once, with its fee, rows, and content; a replay returns the same row", async () => {
    const seed = await seedRouter();
    const payload = report(seed);

    const { id, created } = await recordRoutingRequest(db, blobs, payload, 0);
    expect(created).toBe(true);
    expect(await recordRoutingRequest(db, blobs, payload, 0)).toEqual({ id, created: false });

    const { requests, fees, children } = await rowsFor(payload.request_id);
    expect(requests).toHaveLength(1);
    expect(requests[0]).toMatchObject({
      id, router_id: seed.routerId, conversation_id: "conv-1", zdr: false, selected_reasoning_effort: "high",
    });
    expect(fees).toHaveLength(1);
    expect(fees[0]).toMatchObject({ provider: "dari", managed: true, total_cost_usd: "0.0100000000" });
    expect(children).toBe(4);
    const stored = await blobs.store.read(blobs.bucket, requests[0]!.request_blob_key);
    expect(new TextDecoder().decode(stored!)).toBe(CLIENT_REQUEST);
    // What the person asked is stored for trace search.
    expect(await admin`SELECT organization_id, text FROM routing_request_texts WHERE routing_request_id = ${id}`)
      .toEqual([{ organization_id: seed.organizationId, text: "fix the stripe webhook" }]);
    const [entry] = await admin`SELECT conversation_id FROM routing_prefix_entries WHERE prefix_hash = ${payload.prefix_entry.prefix_hash}`;
    expect(entry).toEqual({ conversation_id: "conv-1" });
  });

  test("concurrent reports of one request store one row and one fee", async () => {
    const seed = await seedRouter();
    const payload = report(seed);

    const stored = await Promise.all([1, 2, 3].map(() => recordRoutingRequest(db, blobs, payload, 0)));

    expect(new Set(stored.map((one) => one.id)).size).toBe(1);
    // Exactly one of them created the row, so only one counts it.
    expect(stored.filter((one) => one.created)).toHaveLength(1);
    const { requests, fees, children } = await rowsFor(payload.request_id);
    expect(requests).toHaveLength(1);
    expect(requests[0]!.id).toBe(stored[0]!.id);
    expect(fees).toHaveLength(1);
    expect(children).toBe(4);
    expect(await blobs.store.read(blobs.bucket, requests[0]!.request_blob_key)).not.toBeNull();
  });

  test("a report on a ZDR router keeps no content", async () => {
    const seed = await seedRouter(true);
    const payload = report(seed);

    await recordRoutingRequest(db, blobs, payload, 0);

    const { requests, children } = await rowsFor(payload.request_id);
    expect(requests[0]).toMatchObject({
      zdr: true,
      error_message: null,
      blob_bucket: null,
      request_blob_key: null,
      selector_reason: null,
      selector_output_blob_key: null,
    });
    expect(children).toBe(0);
  });

  test("a report on another organization's router is refused", async () => {
    const seed = await seedRouter();
    const other = await seedRouter();

    const refused = await recordRoutingRequest(db, blobs, report({ ...seed, routerId: other.routerId }), 0).catch(
      (error: unknown) => error,
    );

    expect(refused).toBeInstanceOf(ReportError);
  });

  test("an out-of-order report never backdates a fresher prefix entry", async () => {
    const seed = await seedRouter();
    const later = report(seed, { received_at: "2026-11-23T10:05:00.000Z" });
    const earlier = report(seed, { received_at: "2026-11-23T10:00:00.000Z", prefix_entry: { ...later.prefix_entry, message_depth: 9 } });

    await recordRoutingRequest(db, blobs, later, 0);
    await recordRoutingRequest(db, blobs, earlier, 0);

    const [entry] = await admin`
      SELECT message_depth, updated_at FROM routing_prefix_entries WHERE prefix_hash = ${later.prefix_entry.prefix_hash}
    `;
    expect(entry.message_depth).toBe(1);
    expect(new Date(entry.updated_at).toISOString()).toBe("2026-11-23T10:05:00.000Z");
  });

  test("an import files under one Imported router with token counts only, once per request ID", async () => {
    const seed = await seedRouter();
    const { router_id: _routerId, ...imported } = report(seed, {
      api_key_id: null,
      provider_call: { stop_reason: "stop", usage: { input_tokens: 10, output_tokens: 5, total_cost_usd: "0.5", pricing_known: true } },
    });
    const args = { organizationId: seed.organizationId, userId: seed.userId, report: imported };
    const first = await recordImportedRequest(db, blobs, args);
    expect(first.created).toBe(true);
    expect(await recordImportedRequest(db, blobs, args)).toEqual({ id: first.id, created: false });
    const second = await recordImportedRequest(db, blobs, { ...args, report: { ...imported, request_id: crypto.randomUUID() } });
    expect(second.created).toBe(true);

    const routers = await admin`
      SELECT id, name, provider_names FROM model_routers WHERE organization_id = ${seed.organizationId} AND client_key = 'dari_imported'
    `;
    expect(routers).toHaveLength(1);
    expect(routers[0].name).toBe("Imported");
    const { requests, fees } = await rowsFor(imported.request_id as string);
    expect(requests[0]).toMatchObject({
      id: first.id,
      router_id: routers[0].id,
      selector_model: null,
      billing_terminal_outcome: null,
      prefix_hash: null,
      provider_input_tokens: "10",
      provider_total_cost_usd: null,
      provider_pricing_known: false,
    });
    expect(fees).toHaveLength(0);
  });

  test("an import for an unknown organization or an invalid report is refused", async () => {
    const seed = await seedRouter();
    const { router_id: _routerId, ...imported } = report(seed, { api_key_id: null });
    const refused = await recordImportedRequest(db, blobs, { organizationId: "org_missing", userId: seed.userId, report: imported }).catch(
      (error: unknown) => error,
    );
    expect(refused).toBeInstanceOf(ImportRefused);
    const invalid = await recordImportedRequest(db, blobs, {
      organizationId: seed.organizationId,
      userId: seed.userId,
      report: { ...imported, status: "nonsense" },
    }).catch((error: unknown) => error);
    expect(invalid).toBeInstanceOf(ReportError);
  });
});
