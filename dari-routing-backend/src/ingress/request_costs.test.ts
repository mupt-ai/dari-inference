import { afterEach, expect, test } from "bun:test";
import { handleRequestCosts } from "./request_costs";

const originalFetch = globalThis.fetch;
const originalUrl = process.env.DARI_BACKEND_INTERNAL_URL;
const originalToken = process.env.DARI_ROUTING_INTERNAL_TOKEN;
const id = "35fcb4c6-5902-40a7-adfe-e9289cab6855";

afterEach(() => {
  globalThis.fetch = originalFetch;
  if (originalUrl === undefined) delete process.env.DARI_BACKEND_INTERNAL_URL;
  else process.env.DARI_BACKEND_INTERNAL_URL = originalUrl;
  if (originalToken === undefined) delete process.env.DARI_ROUTING_INTERNAL_TOKEN;
  else process.env.DARI_ROUTING_INTERNAL_TOKEN = originalToken;
});

function request(body: unknown, key = "routing-key") {
  return new Request("https://routing.dari.dev/v1/request-costs", {
    method: "POST", headers: { Authorization: `Bearer ${key}` },
    body: JSON.stringify(body),
  });
}

test("proxies content-free pricing with inference key and internal auth", async () => {
  process.env.DARI_BACKEND_INTERNAL_URL = "https://backend.example";
  process.env.DARI_ROUTING_INTERNAL_TOKEN = "internal";
  globalThis.fetch = (async (url, init) => {
    expect(String(url)).toBe("https://backend.example/internal/routing/request-costs");
    expect(new Headers(init?.headers).get("X-Dari-Internal-Token")).toBe("internal");
    expect(JSON.parse(String(init?.body))).toEqual({
      api_key: "routing-key", request_ids: [id],
    });
    return Response.json({ data: [{ request_id: id, model_cost_usd: "0.1" }] });
  }) as typeof fetch;
  const response = await handleRequestCosts(request({ request_ids: [id] }));
  expect(response.status).toBe(200);
  expect(response.headers.get("cache-control")).toBe("no-store");
  expect(await response.json()).toEqual({ data: [{ request_id: id, model_cost_usd: "0.1" }] });
});

test("rejects internal tokens and invalid input before any internal lookup", async () => {
  process.env.DARI_ROUTING_INTERNAL_TOKEN = "internal";
  expect((await handleRequestCosts(request({ request_ids: [id] }, "internal"))).status).toBe(401);
  const invalidRequests = [
    { request_ids: [] },
    { request_ids: ["invalid"] },
    { request_ids: Array(1001).fill(id) },
    { request_ids: [id, id] },
  ];
  for (const body of invalidRequests) {
    const response = await handleRequestCosts(request(body));
    expect(response.status).toBe(400);
  }
});

test("does not expose internal errors or credentials", async () => {
  process.env.DARI_BACKEND_INTERNAL_URL = "https://backend.example";
  process.env.DARI_ROUTING_INTERNAL_TOKEN = "internal";
  globalThis.fetch = (async () => new Response("secret details", { status: 401 })) as unknown as typeof fetch;
  const response = await handleRequestCosts(request({ request_ids: [id] }));
  expect(response.status).toBe(401);
  expect(await response.text()).not.toContain("secret details");
});
