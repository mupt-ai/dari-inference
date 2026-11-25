import { expect, test } from "bun:test";

import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { filesystemObjectStore } from "../storage/object_store";
import { ReportError } from "../store/routing_report";
import { ImportRefused } from "../store/routing_requests";
import { hostedActivity } from "./hosted_activity";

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

test("an import's refusals answer as the control plane's did", async () => {
  const recordImport = async (_organizationId: string, _userId: string, report: Record<string, unknown>) => {
    if (report.request_id === "imp_bad") throw new ReportError("status must be one of completed, failed.");
    if (report.request_id === "imp_gone") throw new ImportRefused("Organization or user does not exist.");
    return true;
  };
  const importRequest = hostedActivity(
    { DARI_ACTIVITY_DATABASE_URL: "postgres://reader@127.0.0.1:1/dari" },
    { recordImport },
  ).importRequest!;
  const caller = { organizationId: "org_1", userId: "usr_1" };

  expect(await importRequest(caller, { request_id: "imp_1" })).toBe(true);
  expect(await importRequest(caller, { request_id: "imp_bad" }).catch((error: unknown) => error)).toMatchObject({ status: 422 });
  expect(await importRequest(caller, { request_id: "imp_gone" }).catch((error: unknown) => error)).toMatchObject({ status: 400 });
  expect(await importRequest({ organizationId: "org_1" }, { request_id: "imp_1" }).catch((error: unknown) => error)).toMatchObject({ status: 422 });
});
