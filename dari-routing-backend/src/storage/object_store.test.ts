import { afterEach, expect, test } from "bun:test";
import { mkdtemp, readFile, rm, stat } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { resetGcpAccessTokenForTests } from "../gcp/token";
import { filesystemObjectStore, objectStore } from "./object_store";

const originalFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = originalFetch;
  resetGcpAccessTokenForTests();
});

test("the filesystem store keeps objects at root/bucket/key, as the control plane does", async () => {
  const root = await mkdtemp(join(tmpdir(), "object-store-"));
  try {
    const store = objectStore({ OBJECT_STORE_BACKEND: "filesystem", OBJECT_STORE_FILESYSTEM_ROOT: root });
    await store.write("payloads", "org_1/req_1/request.json", "application/json", new TextEncoder().encode("{}"));

    expect(await readFile(join(root, "payloads", "org_1", "req_1", "request.json"), "utf8")).toBe("{}");
    expect((await stat(join(root, "payloads", "org_1"))).mode & 0o777).toBe(0o777);
    expect(new TextDecoder().decode((await store.read("payloads", "org_1/req_1/request.json"))!)).toBe("{}");
    expect(await store.read("payloads", "org_1/missing.json")).toBeNull();

    await store.delete("payloads", "org_1/req_1/request.json");
    await store.delete("payloads", "org_1/req_1/request.json");
    expect(await store.read("payloads", "org_1/req_1/request.json")).toBeNull();
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

test("the filesystem store refuses keys that leave its root", async () => {
  const store = filesystemObjectStore("/nonexistent-root");
  for (const [bucket, key] of [["b", "../escape"], ["b", "/abs"], ["/abs", "k"], ["..", "k"], ["../x", "k"], ["foo/../../etc", "k"]]) {
    await expect(store.read(bucket!, key!)).rejects.toThrow("Object store paths must be relative and stay within root.");
  }
});

test("the backend must be named", () => {
  expect(() => objectStore({})).toThrow("OBJECT_STORE_BACKEND is required.");
});

test("GCS speaks the JSON API with the metadata server's token", async () => {
  const calls: Array<{ method: string; url: string; authorization: string | null; contentType: string | null }> = [];
  const stored = new Map<string, string>();
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.startsWith("http://metadata.google.internal/")) return Response.json({ access_token: "tok", expires_in: 3600 });
    const headers = new Headers(init?.headers);
    const method = init?.method ?? "GET";
    calls.push({ method, url, authorization: headers.get("authorization"), contentType: headers.get("content-type") });
    const parsed = new URL(url);
    if (method === "POST") {
      stored.set(parsed.searchParams.get("name")!, new TextDecoder().decode(init!.body as Uint8Array));
      return Response.json({});
    }
    const key = decodeURIComponent(parsed.pathname.split("/o/")[1]!);
    if (!stored.has(key)) return new Response("Not Found", { status: 404 });
    if (method === "DELETE") {
      stored.delete(key);
      return new Response(null, { status: 204 });
    }
    return new Response(stored.get(key));
  }) as typeof fetch;

  const store = objectStore({ OBJECT_STORE_BACKEND: "gcs" });
  await store.write("bkt", "org_1/a b.json", "application/json", new TextEncoder().encode("{}"));
  expect(new TextDecoder().decode((await store.read("bkt", "org_1/a b.json"))!)).toBe("{}");
  await store.delete("bkt", "org_1/a b.json");
  await store.delete("bkt", "org_1/a b.json");
  expect(await store.read("bkt", "org_1/a b.json")).toBeNull();

  expect(calls.slice(0, 3)).toEqual([
    {
      method: "POST",
      url: "https://storage.googleapis.com/upload/storage/v1/b/bkt/o?uploadType=media&name=org_1%2Fa%20b.json",
      authorization: "Bearer tok",
      contentType: "application/json",
    },
    {
      method: "GET",
      url: "https://storage.googleapis.com/storage/v1/b/bkt/o/org_1%2Fa%20b.json?alt=media",
      authorization: "Bearer tok",
      contentType: null,
    },
    {
      method: "DELETE",
      url: "https://storage.googleapis.com/storage/v1/b/bkt/o/org_1%2Fa%20b.json",
      authorization: "Bearer tok",
      contentType: null,
    },
  ]);
});

test("a GCS failure other than not-found is an error", async () => {
  globalThis.fetch = (async (input: RequestInfo | URL) =>
    String(input).startsWith("http://metadata.google.internal/")
      ? Response.json({ access_token: "tok", expires_in: 3600 })
      : new Response("forbidden", { status: 403 })) as typeof fetch;
  await expect(objectStore({ OBJECT_STORE_BACKEND: "gcs" }).read("bkt", "k")).rejects.toThrow(
    "GCS download of bkt/k failed with status 403",
  );
});
