import { afterEach, expect, test } from "bun:test";

import { hostedLeaseStore } from "./hosted_lease_store";

const originalFetch = globalThis.fetch;

afterEach(() => {
  delete process.env.DARI_BACKEND_INTERNAL_URL;
  delete process.env.DARI_ROUTING_INTERNAL_TOKEN;
  globalThis.fetch = originalFetch;
});

function controlPlane() {
  process.env.DARI_BACKEND_INTERNAL_URL = "http://backend.test/";
  process.env.DARI_ROUTING_INTERNAL_TOKEN = "internal-token";
  const calls: Array<{ path: string; body: Record<string, unknown> }> = [];
  const rows = new Map<string, Record<string, unknown>>();
  globalThis.fetch = (async (url: string, init: RequestInit) => {
    const path = new URL(url).pathname;
    const body = JSON.parse(String(init.body)) as Record<string, unknown>;
    calls.push({ path, body });
    const key = `${body.router_id}/${body.lease_key}`;
    if (path.endsWith("/leases/lookup")) return Response.json({ lease: rows.get(key) ?? null });
    if (path.endsWith("/leases/delete")) {
      rows.delete(key);
      return Response.json({ applied: true });
    }
    if (path.endsWith("/leases/prune")) return Response.json({ pruned: 0 });
    const { router_id: _router, lease_key: _key, ...value } = body;
    rows.set(key, value);
    return Response.json({ applied: true });
  }) as unknown as typeof fetch;
  return { calls, rows };
}

test("leases round-trip through the control plane under the store's key prefix", async () => {
  const { calls, rows } = controlPlane();
  const store = hostedLeaseStore("rtr_1", "shadow:");
  const expiresAt = Date.parse("2026-11-05T12:30:00.000Z");

  expect(await store.get("conv-1")).toBeUndefined();
  await store.set("conv-1", { model: "openai/gpt-6-luna", reasoningEffort: "high", startTurn: 4, turnsRemaining: 3, expiresAt });
  expect(rows.get("rtr_1/shadow:conv-1")).toEqual({
    model: "openai/gpt-6-luna",
    reasoning_effort: "high",
    start_turn: 4,
    turns_remaining: 3,
    expires_at: "2026-11-05T12:30:00.000Z",
  });
  expect(await store.get("conv-1")).toEqual({
    model: "openai/gpt-6-luna",
    reasoningEffort: "high",
    startTurn: 4,
    turnsRemaining: 3,
    expiresAt,
  });
  await store.delete("conv-1");
  expect(await store.get("conv-1")).toBeUndefined();
  expect(calls.map((call) => call.path)).toEqual([
    "/internal/routing/leases/lookup",
    "/internal/routing/leases",
    "/internal/routing/leases/lookup",
    "/internal/routing/leases/delete",
    "/internal/routing/leases/lookup",
  ]);
});

test("prune reaches the control plane at most once a minute per store scope", async () => {
  const { calls } = controlPlane();
  const store = hostedLeaseStore("rtr_prune", "shadow:");
  await store.pruneExpired(1_000_000);
  await store.pruneExpired(1_030_000);
  await store.pruneExpired(1_061_000);
  await hostedLeaseStore("rtr_prune", "").pruneExpired(1_061_000);
  expect(calls.filter((call) => call.path.endsWith("/prune")).map((call) => call.body)).toEqual([
    { router_id: "rtr_prune" },
    { router_id: "rtr_prune" },
    { router_id: "rtr_prune" },
  ]);
});

test("malformed lookups and failed writes surface as errors", async () => {
  controlPlane();
  globalThis.fetch = (async () =>
    Response.json({ lease: { model: "a/b", reasoning_effort: "huge", start_turn: 0, turns_remaining: 1, expires_at: "soon" } })
  ) as unknown as typeof fetch;
  await expect(hostedLeaseStore("rtr_1").get("conv-1")).rejects.toThrow("malformed");
  globalThis.fetch = (async () => new Response("{}", { status: 404 })) as unknown as typeof fetch;
  await expect(
    hostedLeaseStore("rtr_1").set("conv-1", { model: "a/b", reasoningEffort: "high", startTurn: 0, turnsRemaining: 1, expiresAt: 0 }),
  ).rejects.toThrow("404");
});
