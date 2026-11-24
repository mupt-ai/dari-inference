import { afterEach, expect, test } from "bun:test";

import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { filesystemObjectStore } from "../storage/object_store";
import { hostedActivity } from "./hosted_activity";

const originalFetch = globalThis.fetch;
const originalBaseUrl = process.env.DARI_BACKEND_INTERNAL_URL;
const originalInternalToken = process.env.DARI_ROUTING_INTERNAL_TOKEN;

afterEach(() => {
  globalThis.fetch = originalFetch;
  process.env.DARI_BACKEND_INTERNAL_URL = originalBaseUrl;
  process.env.DARI_ROUTING_INTERNAL_TOKEN = originalInternalToken;
});

function controlPlane(answer: (path: string, body: Record<string, unknown>) => Response): void {
  process.env.DARI_BACKEND_INTERNAL_URL = "http://control-plane.test";
  process.env.DARI_ROUTING_INTERNAL_TOKEN = "internal";
  globalThis.fetch = (async (input, init) =>
    answer(new URL(String(input)).pathname, JSON.parse(String(init?.body)))) as typeof fetch;
}

const activity = () => hostedActivity({ DARI_ACTIVITY_DATABASE_URL: "postgres://reader@127.0.0.1:1/dari" });

test("needs its database", () => {
  expect(() => hostedActivity({})).toThrow("DARI_ACTIVITY_DATABASE_URL is not configured.");
});

test("a retained payload is read from the object store, and a missing one reads as none", async () => {
  const root = await mkdtemp(join(tmpdir(), "activity-blobs-"));
  const store = filesystemObjectStore(root);
  await store.write("bucket", "stored", "application/json", new TextEncoder().encode("{}"));
  const reader = hostedActivity({ DARI_ACTIVITY_DATABASE_URL: "postgres://reader@127.0.0.1:1/dari" }, { store: () => store });

  expect(await reader.readBlob("bucket", "missing")).toBeNull();
  expect(new TextDecoder().decode((await reader.readBlob("bucket", "stored")) as Uint8Array)).toBe("{}");
  await rm(root, { recursive: true, force: true });
});

test("an imported request is stored by the control plane, once", async () => {
  const asked: Array<Record<string, unknown>> = [];
  controlPlane((path, body) => {
    expect(path).toBe("/internal/routing/activity/imports");
    asked.push(body);
    if ((body.request as { request_id: string }).request_id === "imp_bad") {
      return Response.json({ detail: "request.status: Input should be 'completed'" }, { status: 422 });
    }
    return Response.json({ id: "rreq_1", created: asked.length === 1 });
  });
  const caller = { organizationId: "org_1", userId: "usr_1" };
  const importRequest = activity().importRequest!;

  expect(await importRequest(caller, { request_id: "imp_1" })).toBe(true);
  expect(await importRequest(caller, { request_id: "imp_1" })).toBe(false);
  expect(asked[0]).toEqual({ organization_id: "org_1", user_id: "usr_1", request: { request_id: "imp_1" } });
  const refused = await importRequest(caller, { request_id: "imp_bad" }).catch((error: unknown) => error);
  expect(refused).toMatchObject({ status: 422, body: { detail: "request.status: Input should be 'completed'" } });
});
