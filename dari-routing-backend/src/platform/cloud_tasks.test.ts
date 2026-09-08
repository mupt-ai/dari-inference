import { afterEach, beforeEach, expect, test } from "bun:test";

import {
  enqueueRoutingBillingFinalizationTask,
} from "./cloud_tasks";
import { clearGoogleMetadataTokenCache } from "./google_metadata";
import { deferred } from "../test_support/deferred";

const originalFetch = globalThis.fetch;
const originalEnvironment = Object.fromEntries(
  [
    "GOOGLE_CLOUD_PROJECT",
    "BILLING_TASKS_LOCATION",
    "BILLING_FINALIZATION_TASK_QUEUE",
    "GCE_METADATA_HOST",
  ].map((name) => [name, process.env[name]]),
);

beforeEach(() => {
  process.env.GOOGLE_CLOUD_PROJECT = "dari-test";
  process.env.BILLING_TASKS_LOCATION = "us-central1";
  process.env.BILLING_FINALIZATION_TASK_QUEUE = "billing-finalize";
  process.env.GCE_METADATA_HOST = "metadata.test";
  clearGoogleMetadataTokenCache();
});

afterEach(() => {
  globalThis.fetch = originalFetch;
  clearGoogleMetadataTokenCache();
  for (const [name, value] of Object.entries(originalEnvironment)) {
    if (value === undefined) delete process.env[name];
    else process.env[name] = value;
  }
});

test("creates a deterministic task with only queue-locked transport placeholders", async () => {
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, init });
    if (url.includes("/computeMetadata/")) {
      expect(new Headers(init?.headers).get("Metadata-Flavor")).toBe("Google");
      return Response.json({ access_token: "metadata-token", expires_in: 3600 });
    }
    return Response.json({ name: "task" });
  }) as unknown as typeof fetch;

  const payload = '{"request_id":"req_1","amount":"0.001"}';
  await enqueueRoutingBillingFinalizationTask("req_1", payload);

  expect(calls).toHaveLength(2);
  expect(calls[1].url).toBe(
    "https://cloudtasks.googleapis.com/v2/projects/dari-test/locations/us-central1/queues/billing-finalize/tasks",
  );
  expect(new Headers(calls[1].init?.headers).get("Authorization")).toBe(
    "Bearer metadata-token",
  );
  const body = JSON.parse(String(calls[1].init?.body));
  expect(body.task.name).toBe(
    "projects/dari-test/locations/us-central1/queues/billing-finalize/tasks/routing-billing-finalize-req_1",
  );
  expect(body.task.dispatchDeadline).toBe("30s");
  expect(body.task.httpRequest).toEqual({
    httpMethod: "POST",
    url: "https://cloudtasks.invalid/",
    body: Buffer.from(payload).toString("base64"),
  });
  expect(JSON.stringify(body)).not.toContain("oidcToken");
  expect(JSON.stringify(body)).not.toContain("api.internal");
});

test("treats an existing deterministic task as durable success", async () => {
  let metadataCalls = 0;
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    if (String(input).includes("/computeMetadata/")) {
      metadataCalls += 1;
      return Response.json({ access_token: "token", expires_in: 3600 });
    }
    return new Response(null, { status: 409 });
  }) as unknown as typeof fetch;

  await enqueueRoutingBillingFinalizationTask("req_existing", "{}");
  expect(metadataCalls).toBe(1);
});

test("shares one metadata token request across concurrent task creation", async () => {
  const metadataRelease = deferred<void>();
  let metadataCalls = 0;
  let cloudCalls = 0;
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    if (String(input).includes("/computeMetadata/")) {
      metadataCalls += 1;
      await metadataRelease.promise;
      return Response.json({ access_token: "token", expires_in: 3600 });
    }
    cloudCalls += 1;
    return Response.json({ name: "task" });
  }) as unknown as typeof fetch;

  const first = enqueueRoutingBillingFinalizationTask("req_first", "{}");
  const second = enqueueRoutingBillingFinalizationTask("req_second", "{}");
  await Bun.sleep(0);
  expect(metadataCalls).toBe(1);
  metadataRelease.resolve();
  await Promise.all([first, second]);
  expect(metadataCalls).toBe(1);
  expect(cloudCalls).toBe(2);
});

test("retries transient CreateTask failures but not deterministic rejection", async () => {
  let cloudCalls = 0;
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    if (String(input).includes("/computeMetadata/")) {
      return Response.json({ access_token: "token", expires_in: 3600 });
    }
    cloudCalls += 1;
    return cloudCalls === 1
      ? new Response(null, { status: 503 })
      : Response.json({ name: "task" });
  }) as unknown as typeof fetch;
  await enqueueRoutingBillingFinalizationTask("req_retry", "{}");
  expect(cloudCalls).toBe(2);

  clearGoogleMetadataTokenCache();
  cloudCalls = 0;
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    if (String(input).includes("/computeMetadata/")) {
      return Response.json({ access_token: "token", expires_in: 3600 });
    }
    cloudCalls += 1;
    return new Response(null, { status: 400 });
  }) as unknown as typeof fetch;
  await expect(
    enqueueRoutingBillingFinalizationTask("req_invalid", "{}"),
  ).rejects.toThrow("HTTP 400");
  expect(cloudCalls).toBe(1);
});

test("fails explicitly when the queue identity is not configured", async () => {
  delete process.env.BILLING_FINALIZATION_TASK_QUEUE;
  await expect(
    enqueueRoutingBillingFinalizationTask("req_1", "{}"),
  ).rejects.toThrow("BILLING_FINALIZATION_TASK_QUEUE is not configured");
});

