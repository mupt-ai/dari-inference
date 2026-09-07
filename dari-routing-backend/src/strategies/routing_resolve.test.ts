import { afterEach, expect, test } from "bun:test";

import { ROUTING_PREFIX_HASHES_MAX_COUNT } from "../platform/routing_contract";
import { resolveRouter } from "./routing";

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

test("preserves structured billing admission denials", async () => {
  configureInternalBackend();
  globalThis.fetch = (async () =>
    Response.json(
      {
        detail: {
          code: "concurrency_limited",
          message: "The organization has reached its concurrent request limit.",
          action: "retry_later",
          retry_after_seconds: 1,
        },
      },
      { status: 402 },
    )) as unknown as typeof fetch;

  await expect(
    resolveRouter({
      routerId: "rtr_1",
      apiKey: "dak_1",
      admission: { requestId: "req_1", kind: "routed_inference" },
    }),
  ).rejects.toMatchObject({
    status: 402,
    code: "concurrency_limited",
    action: "retry_later",
    retryAfterSeconds: 1,
    message: "The organization has reached its concurrent request limit.",
  });
});

test("accepts an explicit null retry delay without fabricating one", async () => {
  configureInternalBackend();
  globalThis.fetch = (async () =>
    Response.json(
      {
        detail: {
          code: "billing_setup_pending",
          message: "Billing setup is in progress.",
          action: "retry_later",
          retry_after_seconds: null,
        },
      },
      { status: 402 },
    )) as unknown as typeof fetch;

  try {
    await resolveRouter({
      routerId: "rtr_1",
      apiKey: "dak_1",
      admission: { requestId: "req_1", kind: "routed_inference" },
    });
    throw new Error("Expected resolveRouter to reject.");
  } catch (error) {
    expect(error).toMatchObject({
      status: 402,
      code: "billing_setup_pending",
      action: "retry_later",
    });
    expect((error as { retryAfterSeconds?: number }).retryAfterSeconds).toBeUndefined();
  }
});

test("measures billing denial messages in Unicode code points", async () => {
  configureInternalBackend();
  const message = "🫥".repeat(500);
  globalThis.fetch = (async () =>
    Response.json(
      {
        detail: {
          code: "billing_setup_pending",
          message,
          action: "retry_later",
        },
      },
      { status: 402 },
    )) as unknown as typeof fetch;

  await expect(
    resolveRouter({ routerId: "rtr_1", apiKey: "dak_1" }),
  ).rejects.toMatchObject({
    status: 402,
    code: "billing_setup_pending",
    message,
  });

  globalThis.fetch = (async () =>
    Response.json(
      {
        detail: {
          code: "billing_setup_pending",
          message: `${message}🫥`,
          action: "retry_later",
        },
      },
      { status: 402 },
    )) as unknown as typeof fetch;

  await expect(
    resolveRouter({ routerId: "rtr_1", apiKey: "dak_1" }),
  ).rejects.toMatchObject({
    status: 502,
    code: "routing_key_resolution_failed",
  });
});

test("masks malformed or unrecognized billing denial details", async () => {
  configureInternalBackend();
  for (const detail of [
    {
      code: "concurrency_limited",
      message: "private detail",
      action: "unknown_action",
    },
    {
      code: "unknown_billing_code",
      message: "private detail",
      action: "retry_later",
    },
    {
      code: "concurrency_limited",
      message: "private detail",
      action: "contact_support",
    },
    {
      code: "concurrency_limited",
      message: "private detail",
      action: "retry_later",
      retry_after_seconds: 0,
    },
    {
      code: "concurrency_limited",
      message: "private detail",
      action: "retry_later",
      retry_after_seconds: 3_601,
    },
    {
      code: "concurrency_limited",
      message: "x".repeat(501),
      action: "retry_later",
    },
  ]) {
    globalThis.fetch = (async () =>
      Response.json({ detail }, { status: 402 })) as unknown as typeof fetch;
    await expect(
      resolveRouter({ routerId: "rtr_1", apiKey: "dak_1" }),
    ).rejects.toMatchObject({
      status: 502,
      code: "routing_key_resolution_failed",
      message: "Router resolution failed.",
    });
  }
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

test("forwards explicit admission and preserves the exact control-plane stamp", async () => {
  configureInternalBackend();
  let body: Record<string, unknown> | undefined;
  globalThis.fetch = (async (_input, init) => {
    body = JSON.parse(String(init?.body));
    return Response.json({
      ...resolvedRouterBody(),
      billing_policy_version: "savings_v1",
      admitted_at: "2026-08-31T00:00:00.123456+00:00",
    });
  }) as typeof fetch;

  const resolved = await resolveRouter({
    routerId: "rtr_1",
    apiKey: "dak_1",
    admission: {
      requestId: "req_1",
      kind: "routed_inference",
    },
  });

  expect(body?.admission).toEqual({
    request_id: "req_1",
    kind: "routed_inference",
  });
  expect(resolved.billing_policy_version).toBe("savings_v1");
  expect(resolved.admitted_at).toBe("2026-08-31T00:00:00.123456+00:00");
});

test("rejects missing, partial, malformed, or unsolicited admission stamps", async () => {
  configureInternalBackend();
  const admission = {
    requestId: "req_1",
    kind: "routed_inference" as const,
  };
  for (const body of [
    resolvedRouterBody(),
    { ...resolvedRouterBody(), billing_policy_version: "savings_v1" },
    {
      ...resolvedRouterBody(),
      billing_policy_version: "future_v2",
      admitted_at: "2026-08-31T00:00:00Z",
    },
    {
      ...resolvedRouterBody(),
      billing_policy_version: "savings_v1",
      admitted_at: "2026-08-31T00:00:00",
    },
  ]) {
    globalThis.fetch = (async () => Response.json(body)) as unknown as typeof fetch;
    await expect(resolveRouter({ routerId: "rtr_1", apiKey: "dak_1", admission }))
      .rejects.toMatchObject({ code: "routing_key_resolution_failed" });
  }

  globalThis.fetch = (async () => Response.json({
    ...resolvedRouterBody(),
    billing_policy_version: "legacy",
    admitted_at: "2026-08-31T00:00:00Z",
  })) as unknown as typeof fetch;
  await expect(resolveRouter({ routerId: "rtr_1", apiKey: "dak_1" }))
    .rejects.toMatchObject({ code: "routing_key_resolution_failed" });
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
