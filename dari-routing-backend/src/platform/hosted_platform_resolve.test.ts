import { afterEach, expect, test } from "bun:test";

import { ROUTING_PREFIX_HASHES_MAX_COUNT } from "@mupt-ai/dari-gateway/platform/routing_contract";
import { resolveRouter } from "./hosted_platform";

const originalFetch = globalThis.fetch;

afterEach(() => {
  delete process.env.DARI_BACKEND_INTERNAL_URL;
  delete process.env.DARI_ROUTING_INTERNAL_TOKEN;
  globalThis.fetch = originalFetch;
});

test("masks backend resolve errors before returning them to clients", async () => {
  configureInternalBackend();
  globalThis.fetch = (async () =>
    new Response(JSON.stringify({ detail: "Missing or invalid internal token." }), {
      status: 401,
      statusText: "Unauthorized",
      headers: { "Content-Type": "application/json" },
    })) as unknown as typeof fetch;
  await expect(resolveRouter({ routerId: "rtr_1", apiKey: "dak_1" })).rejects.toThrow(
    "Missing or invalid router/API key.",
  );

  globalThis.fetch = (async () =>
    new Response(JSON.stringify({ detail: "database fail" }), {
      status: 500,
      headers: { "Content-Type": "application/json" },
    })) as unknown as typeof fetch;
  await expect(resolveRouter({ routerId: "rtr_1", apiKey: "dak_1" })).rejects.toThrow(
    "Router resolution failed.",
  );

  globalThis.fetch = (async () => {
    throw new Error("network failure with secret detail");
  }) as unknown as typeof fetch;
  await expect(resolveRouter({ routerId: "rtr_1", apiKey: "dak_1" })).rejects.toThrow(
    "Router resolution failed.",
  );
});

test("surfaces expected personal subscription resolution errors", async () => {
  configureInternalBackend();
  globalThis.fetch = (async () =>
    Response.json(
      {
        detail: {
          code: "personal_subscription_unavailable",
          message:
            "Your Anthropic subscription is unavailable. Reconnect it at https://app.dari.dev/credentials.",
        },
      },
      { status: 424 },
    )) as unknown as typeof fetch;

  await expect(
    resolveRouter({ routerId: "rtr_1", apiKey: "dak_1" }),
  ).rejects.toMatchObject({
    status: 424,
    code: "personal_subscription_unavailable",
    message:
      "Your Anthropic subscription is unavailable. Reconnect it at https://app.dari.dev/credentials.",
  });
});

test("masks unrecognized failed-dependency details", async () => {
  configureInternalBackend();
  globalThis.fetch = (async () =>
    Response.json(
      { detail: { code: "database_error", message: "private database detail" } },
      { status: 424 },
    )) as unknown as typeof fetch;

  await expect(resolveRouter({ routerId: "rtr_1", apiKey: "dak_1" })).rejects.toMatchObject({
    status: 502,
    code: "routing_key_resolution_failed",
    message: "Router resolution failed.",
  });
});

test("requires canonical router and explicit key attribution", async () => {
  configureInternalBackend();
  for (const body of [
    { api_key_id: null, attributed_user_id: null },
    { router_id: "rtr_1" },
    { router_id: "rtr_1", api_key_id: null },
    { router_id: "rtr_1", api_key_id: null, attributed_user_id: 123 },
  ]) {
    globalThis.fetch = (async () => Response.json(body)) as unknown as typeof fetch;
    await expect(resolveRouter({ routerId: "rtr_1", apiKey: "dak_1" })).rejects.toThrow(
      "Router resolution failed.",
    );
  }

  globalThis.fetch = resolvedRouterFetch();
  const resolved = await resolveRouter({ routerId: "rtr_1", apiKey: "dak_1" });
  expect(resolved.router_id).toBe("rtr_1");
  expect(resolved.api_key_id).toBeNull();
  expect(resolved.attributed_user_id).toBeNull();
});

test("retries one dropped resolve call and gives up after the second", async () => {
  configureInternalBackend();
  let attempts = 0;
  globalThis.fetch = (async () => {
    attempts += 1;
    if (attempts === 1) throw new TypeError("connection reset");
    return Response.json(resolvedRouterBody());
  }) as unknown as typeof fetch;
  const resolved = await resolveRouter({ routerId: "rtr_1", apiKey: "dak_1" });
  expect(resolved.router_id).toBe("rtr_1");
  expect(attempts).toBe(2);

  attempts = 0;
  globalThis.fetch = (async () => {
    attempts += 1;
    throw new TypeError("connection reset");
  }) as unknown as typeof fetch;
  await expect(resolveRouter({ routerId: "rtr_1", apiKey: "dak_1" })).rejects.toMatchObject({
    status: 502,
    code: "routing_key_resolution_failed",
  });
  expect(attempts).toBe(2);
});

test("caps router prefix lookups to the internal contract limit", async () => {
  configureInternalBackend();
  const hashes = Array.from(
    { length: ROUTING_PREFIX_HASHES_MAX_COUNT + 2 },
    (_, index) => index.toString(16).padStart(64, "0"),
  );
  let body: Record<string, unknown> | undefined;
  globalThis.fetch = (async (_input, init) => {
    body = JSON.parse(String(init?.body)) as Record<string, unknown>;
    return Response.json(resolvedRouterBody());
  }) as typeof fetch;

  await resolveRouter({ routerId: "rtr_1", apiKey: "dak_1", prefixHashes: hashes });

  expect(body?.prefix_hashes).toEqual(hashes.slice(-ROUTING_PREFIX_HASHES_MAX_COUNT));
});

test("requests the public eval catalog only for experiment resolves", async () => {
  configureInternalBackend();
  const bodies: Record<string, unknown>[] = [];
  globalThis.fetch = (async (_input, init) => {
    bodies.push(JSON.parse(String(init?.body)) as Record<string, unknown>);
    return Response.json(resolvedRouterBody());
  }) as typeof fetch;

  await resolveRouter({ routerId: "rtr_1", apiKey: "dak_1" });
  await resolveRouter({
    routerId: "rtr_1",
    apiKey: "dak_1",
    includePublicEvalCatalog: true,
  });

  expect(bodies).toEqual([
    { api_key: "dak_1" },
    { api_key: "dak_1", include_public_eval_catalog: true },
  ]);
});

function configureInternalBackend(): void {
  process.env.DARI_BACKEND_INTERNAL_URL = "https://api.internal";
  process.env.DARI_ROUTING_INTERNAL_TOKEN = "internal-token";
}

function resolvedRouterFetch(): typeof fetch {
  return (async () => Response.json(resolvedRouterBody())) as unknown as typeof fetch;
}

function resolvedRouterBody() {
  return {
    router_id: "rtr_1",
    api_key_id: null,
    attributed_user_id: null,
  };
}
