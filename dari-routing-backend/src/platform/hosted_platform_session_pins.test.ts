import { afterEach, expect, test } from "bun:test";

import { hostedPlatform } from "./hosted_platform";

const originalFetch = globalThis.fetch;

afterEach(() => {
  delete process.env.DARI_BACKEND_INTERNAL_URL;
  delete process.env.DARI_ROUTING_INTERNAL_TOKEN;
  globalThis.fetch = originalFetch;
});

test("session pins round-trip through the control plane's internal API", async () => {
  process.env.DARI_BACKEND_INTERNAL_URL = "http://backend.test/";
  process.env.DARI_ROUTING_INTERNAL_TOKEN = "internal-token";
  const calls: Array<{ url: string; body: unknown }> = [];
  let stored: Record<string, unknown> | null = null;
  globalThis.fetch = (async (url: string, init: RequestInit) => {
    const body = JSON.parse(String(init.body)) as Record<string, unknown>;
    calls.push({ url, body });
    if (url.endsWith("/lookup")) return Response.json({ pin: stored });
    stored = { model: body.model, reasoning_effort: body.reasoning_effort };
    return Response.json({ applied: true });
  }) as unknown as typeof fetch;

  const key = { routerId: "rtr_1", pinKey: "hconv_main" };
  expect(await hostedPlatform.readSessionPin(key)).toBeNull();
  await hostedPlatform.writeSessionPin({ ...key, model: "anthropic/claude-opus-5-5", reasoningEffort: "high" });
  expect(await hostedPlatform.readSessionPin(key)).toEqual({
    model: "anthropic/claude-opus-5-5",
    reasoningEffort: "high",
  });
  expect(calls.map((call) => call.url)).toEqual([
    "http://backend.test/internal/routing/session-pins/lookup",
    "http://backend.test/internal/routing/session-pins",
    "http://backend.test/internal/routing/session-pins/lookup",
  ]);
  expect(calls[1]!.body).toEqual({
    router_id: "rtr_1",
    pin_key: "hconv_main",
    model: "anthropic/claude-opus-5-5",
    reasoning_effort: "high",
  });
});

test("session pin failures and malformed pins throw", async () => {
  process.env.DARI_BACKEND_INTERNAL_URL = "http://backend.test";
  process.env.DARI_ROUTING_INTERNAL_TOKEN = "internal-token";
  const key = { routerId: "rtr_1", pinKey: "hconv_main" };
  globalThis.fetch = (async () => Response.json({ pin: { model: "a/b", reasoning_effort: "huge" } })) as unknown as typeof fetch;
  await expect(hostedPlatform.readSessionPin(key)).rejects.toThrow("malformed pin");
  globalThis.fetch = (async () => new Response("{}", { status: 404 })) as unknown as typeof fetch;
  await expect(hostedPlatform.readSessionPin(key)).rejects.toThrow("status 404");
  await expect(
    hostedPlatform.writeSessionPin({ ...key, model: "a/b", reasoningEffort: "off" }),
  ).rejects.toThrow("status 404");
});
