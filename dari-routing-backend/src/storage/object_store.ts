import { chmod, mkdir, rm } from "node:fs/promises";
import { join } from "node:path";
import { gcpAccessToken } from "../gcp/token";

type Env = Record<string, string | undefined>;

/**
 * Blobs the control plane stores (`object_store.py`), at the same
 * bucket and object key, so either side reads what the other wrote.
 */
export type ObjectStore = {
  write(bucket: string, objectKey: string, contentType: string, payload: Uint8Array): Promise<void>;
  /** The object's bytes, or null when nothing is stored there. */
  read(bucket: string, objectKey: string): Promise<Uint8Array | null>;
  /** Deleting an object that is not there is not an error. */
  delete(bucket: string, objectKey: string): Promise<void>;
};

/** The store `OBJECT_STORE_BACKEND` names, as the control plane reads it. */
export function objectStore(env: Env = process.env): ObjectStore {
  const backend = (env.OBJECT_STORE_BACKEND ?? env.DARI_OBJECT_STORE_BACKEND)?.trim();
  if (backend === "gcs") return gcsObjectStore();
  if (backend === "filesystem") {
    return filesystemObjectStore(env.OBJECT_STORE_FILESYSTEM_ROOT?.trim() || "/tmp/agent-host-object-store");
  }
  if (!backend) throw new Error("OBJECT_STORE_BACKEND is required.");
  throw new Error(`Unsupported OBJECT_STORE_BACKEND ${JSON.stringify(backend)}.`);
}

const GCS_API = "https://storage.googleapis.com";

function gcsObjectStore(): ObjectStore {
  const objectUrl = (bucket: string, key: string) =>
    `${GCS_API}/storage/v1/b/${encodeURIComponent(bucket)}/o/${encodeURIComponent(key)}`;
  const call = async (url: string, init: RequestInit = {}) =>
    await fetch(url, {
      ...init,
      headers: { ...(init.headers as Record<string, string>), authorization: `Bearer ${await gcpAccessToken()}` },
    });
  const fail = async (action: string, bucket: string, key: string, response: Response) =>
    new Error(`GCS ${action} of ${bucket}/${key} failed with status ${response.status}: ${await response.text()}`);

  return {
    async write(bucket, key, contentType, payload) {
      const url = `${GCS_API}/upload/storage/v1/b/${encodeURIComponent(bucket)}/o?uploadType=media&name=${encodeURIComponent(key)}`;
      const response = await call(url, { method: "POST", headers: { "content-type": contentType }, body: payload as Uint8Array<ArrayBuffer> });
      if (!response.ok) throw await fail("upload", bucket, key, response);
    },
    async read(bucket, key) {
      const response = await call(`${objectUrl(bucket, key)}?alt=media`);
      if (response.status === 404) return null;
      if (!response.ok) throw await fail("download", bucket, key, response);
      return new Uint8Array(await response.arrayBuffer());
    },
    async delete(bucket, key) {
      const response = await call(objectUrl(bucket, key), { method: "DELETE" });
      if (response.status === 404 || response.ok) return;
      throw await fail("delete", bucket, key, response);
    },
  };
}

/** Local shared filesystem for Docker Compose: `<root>/<bucket>/<object_key>`. */
export function filesystemObjectStore(root: string): ObjectStore {
  const pathOf = (bucket: string, key: string) => {
    // Python's Path(bucket, *Path(key).parts): empty and "." parts collapse;
    // absolute paths and ".." are refused so nothing escapes the root.
    const parts = [...bucket.split("/"), ...key.split("/")].filter((part) => part !== "" && part !== ".");
    if (bucket.startsWith("/") || key.startsWith("/") || parts.includes("..")) {
      throw new Error("Object store paths must be relative and stay within root.");
    }
    return { path: join(root, ...parts), dirs: parts.slice(0, -1) };
  };

  return {
    async write(bucket, key, _contentType, payload) {
      const { path, dirs } = pathOf(bucket, key);
      await mkdir(join(root, ...dirs), { recursive: true });
      // The API and routing containers write as different users; like the
      // control plane, open every directory on the way to everyone.
      for (let depth = 0; depth <= dirs.length; depth += 1) {
        await chmod(join(root, ...dirs.slice(0, depth)), 0o777).catch(() => undefined);
      }
      await Bun.write(path, payload);
    },
    async read(bucket, key) {
      const file = Bun.file(pathOf(bucket, key).path);
      if (!(await file.exists())) return null;
      return new Uint8Array(await file.arrayBuffer());
    },
    async delete(bucket, key) {
      await rm(pathOf(bucket, key).path, { force: true });
    },
  };
}
