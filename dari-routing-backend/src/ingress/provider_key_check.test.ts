import { afterEach, expect, test } from "bun:test";
import { handleProviderKeyCheck } from "./provider_key_check";

const originalFetch = globalThis.fetch;
const originalToken = process.env.DARI_ROUTING_INTERNAL_TOKEN;

afterEach(() => {
  globalThis.fetch = originalFetch;
  if (originalToken === undefined) delete process.env.DARI_ROUTING_INTERNAL_TOKEN;
  else process.env.DARI_ROUTING_INTERNAL_TOKEN = originalToken;
});

function request(body: unknown, token = "internal") {
  return new Request("https://routing.dari.dev/internal/provider-keys/check", {
    method: "POST",
    headers: { "X-Dari-Internal-Token": token },
    body: JSON.stringify(body),
  });
}

test("reports the provider's answer for a key", async () => {
  process.env.DARI_ROUTING_INTERNAL_TOKEN = "internal";
  const calls: { url: string; key: string | null }[] = [];
  globalThis.fetch = (async (url, init) => {
    const key = new Headers(init?.headers).get("x-api-key");
    calls.push({ url: String(url), key });
    return new Response(null, { status: key === "sk-ant-good" ? 200 : 401 });
  }) as typeof fetch;

  const rejected = await handleProviderKeyCheck(request({ provider: "anthropic", key: "sk-ant-bad" }));
  expect(await rejected.json()).toEqual({ result: "rejected", status: 401 });
  const valid = await handleProviderKeyCheck(request({ provider: "anthropic", key: "sk-ant-good" }));
  expect(await valid.json()).toEqual({ result: "valid" });
  expect(calls).toEqual([
    { url: "https://api.anthropic.com/v1/models", key: "sk-ant-bad" },
    { url: "https://api.anthropic.com/v1/models", key: "sk-ant-good" },
  ]);
});

test("refuses callers without the internal token before calling any provider", async () => {
  process.env.DARI_ROUTING_INTERNAL_TOKEN = "internal";
  globalThis.fetch = (async () => {
    throw new Error("no provider call expected");
  }) as unknown as typeof fetch;
  const response = await handleProviderKeyCheck(request({ provider: "anthropic", key: "k" }, "wrong"));
  expect(response.status).toBe(401);
});
