import { afterEach, beforeEach, expect, test } from "bun:test";
import { Scope } from "@sentry/bun";

import {
  initSentry,
  shutdownSentry,
  type SentryClientApi,
} from "../observability/sentry";
import { clearGoogleMetadataTokenCache } from "../platform/google_metadata";
import {
  routingBillingProviderAttemptFacts,
  RoutingBillingFinalization,
} from "./billing_finalization";
import { drainBackgroundTelemetry } from "./background";

const originalFetch = globalThis.fetch;
const environmentNames = [
  "GOOGLE_CLOUD_PROJECT",
  "BILLING_TASKS_LOCATION",
  "BILLING_FINALIZATION_TASK_QUEUE",
  "GCE_METADATA_HOST",
] as const;
const originalEnvironment = Object.fromEntries(
  environmentNames.map((name) => [name, process.env[name]]),
);

beforeEach(() => {
  process.env.GOOGLE_CLOUD_PROJECT = "dari-test";
  process.env.BILLING_TASKS_LOCATION = "us-central1";
  process.env.BILLING_FINALIZATION_TASK_QUEUE = "billing-finalize";
  process.env.GCE_METADATA_HOST = "metadata.test";
  clearGoogleMetadataTokenCache();
});

afterEach(async () => {
  await drainBackgroundTelemetry();
  await shutdownSentry();
  globalThis.fetch = originalFetch;
  clearGoogleMetadataTokenCache();
  for (const name of environmentNames) {
    const value = originalEnvironment[name];
    if (value === undefined) delete process.env[name];
    else process.env[name] = value;
  }
});

test("legacy finalization is a local no-op", async () => {
  let fetchCalls = 0;
  globalThis.fetch = (async () => {
    fetchCalls += 1;
    return Response.json({});
  }) as unknown as typeof fetch;
  await createFinalization("legacy").freeze("completed", [], null).persist();
  expect(fetchCalls).toBe(0);
});

test("exposes durability only from an explicit terminal freeze", () => {
  let fetchCalls = 0;
  globalThis.fetch = (async () => {
    fetchCalls += 1;
    return Response.json({});
  }) as unknown as typeof fetch;
  const finalization = createFinalization("savings_v1");

  expect("ensureDurable" in finalization).toBeFalse();
  expect("persist" in finalization).toBeFalse();
  expect(fetchCalls).toBe(0);
});

test("enqueues one task with one immutable terminal payload", async () => {
  const taskBodies: string[] = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.includes("/computeMetadata/")) {
      return Response.json({ access_token: "token", expires_in: 3600 });
    }
    expect(url).toStartWith("https://cloudtasks.googleapis.com/v2/");
    const httpRequest = recordValue(
      recordValue(JSON.parse(String(init?.body)), "task"),
      "httpRequest",
    );
    const encoded = httpRequest.body;
    if (typeof encoded !== "string") throw new Error("Expected a task body.");
    taskBodies.push(Buffer.from(encoded, "base64").toString("utf8"));
    return Response.json({ name: "task" });
  }) as unknown as typeof fetch;
  const finalization = createFinalization("savings_v1");
  const firstTerminal = finalization.freeze("completed", [], null);
  const secondTerminal = finalization.freeze(
    "provider_failed",
    [attemptFacts({ model: "should-not-win" })],
    1,
  );
  const first = firstTerminal.readPayload();
  await Promise.all([firstTerminal.persist(), secondTerminal.persist()]);

  expect(secondTerminal).toBe(firstTerminal);
  expect(secondTerminal.readPayload()).toEqual(first);
  expect(taskBodies).toHaveLength(1);
  expect(JSON.parse(taskBodies[0])).toEqual(first);
  expect(first.admitted_at).toBe("2026-08-31T00:00:00.123456+00:00");
  expect(Date.parse(first.finalized_at)).toBeGreaterThanOrEqual(
    Date.parse(first.admitted_at),
  );
});

test("a future microsecond admission cannot finalize a fraction early", () => {
  const admittedAt = "2999-08-31T00:00:00.123456+00:00";
  const finalization = new RoutingBillingFinalization({
    requestId: "req_future",
    organizationId: "org_1",
    admission: { billingPolicyVersion: "savings_v1", admittedAt },
  });
  expect(
    finalization.freeze("provider_failed", [], null).readPayload().finalized_at,
  ).toBe(admittedAt);
});

test("a rejected enqueue rejects persist without a second attempt", async () => {
  let createTaskCalls = 0;
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    if (String(input).includes("/computeMetadata/")) {
      return Response.json({ access_token: "token", expires_in: 3600 });
    }
    createTaskCalls += 1;
    return new Response(null, { status: 400 });
  }) as unknown as typeof fetch;
  const terminal = createFinalization("savings_v1").freeze("completed", [], null);

  await expect(terminal.persist()).rejects.toThrow("HTTP 400");
  await expect(terminal.persist()).rejects.toThrow("HTTP 400");
  expect(createTaskCalls).toBe(1);
});

test("best-effort settlement is shared and reports one failure", async () => {
  const captured: unknown[] = [];
  initSentry(
    { SENTRY_DSN: "https://key@sentry.invalid/1" },
    capturingSentrySdk(captured),
  );
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    if (String(input).includes("/computeMetadata/")) {
      return Response.json({ access_token: "token", expires_in: 3600 });
    }
    return new Response(null, { status: 400 });
  }) as unknown as typeof fetch;
  const terminal = createFinalization("savings_v1").freeze("completed", [], null);

  const first = terminal.persistBestEffort();
  const second = terminal.persistBestEffort();
  expect(second).toBe(first);
  await Promise.all([first, second]);

  expect(captured).toHaveLength(1);
});

test("preserves raw monetary strings and requires all authoritative components", () => {
  const message = { responseId: "provider_1" };
  const usage = {
    input: 10,
    cacheRead: 2,
    cacheWrite: 3,
    output: 4,
    totalTokens: 19,
    cost: {
      input: 1e-8,
      cacheRead: 0.000000003,
      cacheWrite: 0.000000004,
      output: 0.000000005,
      total: 0.000000022,
    },
  };
  const facts = (
    overrides: Partial<Parameters<typeof routingBillingProviderAttemptFacts>[0]> = {},
  ) =>
    attemptFacts({
      providerMessage: message,
      usage,
      providerPricingKnown: true,
      ...overrides,
    });

  expect(facts()).toMatchObject({
    provider_request_id: "provider_1",
    provider_input_cost_usd: "1e-8",
    provider_cache_read_cost_usd: "3e-9",
    provider_cache_write_cost_usd: "4e-9",
    provider_output_cost_usd: "5e-9",
    provider_cost_usd: "2.2e-8",
    provider_pricing_known: true,
  });

  expect(
    facts({ usage: { ...usage, cost: { ...usage.cost, cacheWrite: undefined } } }),
  ).toMatchObject({
    provider_input_cost_usd: null,
    provider_cache_read_cost_usd: null,
    provider_cache_write_cost_usd: null,
    provider_output_cost_usd: null,
    provider_cost_usd: null,
    provider_pricing_known: false,
  });

  expect(
    facts({ usage: { ...usage, input: -1 } }).provider_input_tokens,
  ).toBeNull();
});

function attemptFacts(
  changes: Partial<Parameters<typeof routingBillingProviderAttemptFacts>[0]> = {},
) {
  return routingBillingProviderAttemptFacts({
    provider: "openai",
    model: "openai/model",
    providerKeySource: "managed",
    role: "primary",
    attempt: 1,
    outcome: "completed",
    providerMessage: null,
    usage: null,
    providerPricingKnown: false,
    ...changes,
  });
}

function createFinalization(
  billingPolicyVersion: "legacy" | "savings_v1",
): RoutingBillingFinalization {
  return new RoutingBillingFinalization({
    requestId: "req_1",
    organizationId: "org_1",
    admission: {
      billingPolicyVersion,
      admittedAt: "2026-08-31T00:00:00.123456+00:00",
    },
  });
}

function recordValue(value: unknown, key: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new Error(`Expected ${key} container.`);
  }
  const child = (value as Record<string, unknown>)[key];
  if (typeof child !== "object" || child === null || Array.isArray(child)) {
    throw new Error(`Expected ${key}.`);
  }
  return child as Record<string, unknown>;
}

function capturingSentrySdk(captured: unknown[]): SentryClientApi {
  const withScope: SentryClientApi["withScope"] = <T>(
    scopeOrCallback: Scope | undefined | ((scope: Scope) => T),
    callback?: (scope: Scope) => T,
  ): T => {
    const scope =
      typeof scopeOrCallback === "function"
        ? new Scope()
        : (scopeOrCallback ?? new Scope());
    const activeCallback =
      typeof scopeOrCallback === "function" ? scopeOrCallback : callback;
    if (!activeCallback) throw new Error("withScope callback is required");
    return activeCallback(scope);
  };
  return {
    initWithoutDefaultIntegrations() {
      return undefined;
    },
    onUncaughtExceptionIntegration() {
      return { name: "OnUncaughtException" };
    },
    onUnhandledRejectionIntegration() {
      return { name: "OnUnhandledRejection" };
    },
    withScope,
    captureException(error) {
      captured.push(error);
      return "evt_test";
    },
    async close() {
      return true;
    },
  };
}
