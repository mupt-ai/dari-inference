import type { JsonObject } from "../types.js";

export interface SandboxConfig {
  workdir: string;
  timeoutMs?: number | undefined;
  snapshotTtlMs?: number | null | undefined;
}

export interface SandboxTestFile {
  path: string;
  content: string;
}

export interface SandboxRootSnapshotCacheOptions {
  cachePath: string;
  key: string;
  keyDetails: JsonObject;
}

export interface SandboxRootSnapshotCacheEntry {
  schemaVersion: 1;
  kind: "sandbox_root_snapshot_cache_entry";
  key: string;
  keyDetails: JsonObject;
  rootSnapshotId: string;
  createdAt: string;
  ttlMs: number | null;
  expiresAt: string | null;
}

export interface SandboxRootSnapshotCacheResult {
  status: "disabled" | "hit" | "miss";
  cachePath?: string | undefined;
  key?: string | undefined;
  rootSnapshotId?: string | undefined;
  entryCreatedAt?: string | undefined;
  expiresAt?: string | null | undefined;
}
