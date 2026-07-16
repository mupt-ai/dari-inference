import { mkdir, readFile, rm } from "node:fs/promises";
import { writeJson } from "../storage/jsonl.js";
import type { JsonObject } from "../types.js";
import type { SandboxRootSnapshotCacheEntry, SandboxRootSnapshotCacheOptions } from "./types.js";

interface RootSnapshotCacheFile {
  schemaVersion: 1;
  kind: "sandbox_root_snapshot_cache";
  updatedAt: string;
  entries: Record<string, SandboxRootSnapshotCacheEntry>;
}

const locks = new Map<string, Promise<void>>();

export async function readRootSnapshotCacheEntry(
  options: SandboxRootSnapshotCacheOptions,
  now: Date = new Date(),
): Promise<SandboxRootSnapshotCacheEntry | undefined> {
  return await withCacheLock(options.cachePath, async () => {
    const file = await readCacheFile(options.cachePath, { tolerateInvalid: true });
    const entry = file.entries[options.key];
    if (entry === undefined) return undefined;
    if (entry.expiresAt !== null && Date.parse(entry.expiresAt) <= now.getTime()) return undefined;
    return entry;
  });
}

export async function writeRootSnapshotCacheEntry(options: {
  cache: SandboxRootSnapshotCacheOptions;
  rootSnapshotId: string;
  ttlMs: number | null;
  createdAt: string;
}): Promise<SandboxRootSnapshotCacheEntry> {
  return await withCacheLock(options.cache.cachePath, async () => {
    const file = await readCacheFile(options.cache.cachePath, { tolerateInvalid: false });
    const entry: SandboxRootSnapshotCacheEntry = {
      schemaVersion: 1,
      kind: "sandbox_root_snapshot_cache_entry",
      key: options.cache.key,
      keyDetails: options.cache.keyDetails,
      rootSnapshotId: options.rootSnapshotId,
      createdAt: options.createdAt,
      ttlMs: options.ttlMs,
      expiresAt: expiresAt(options.createdAt, options.ttlMs),
    };
    file.entries[options.cache.key] = entry;
    await writeJson(options.cache.cachePath, {
      ...file,
      updatedAt: options.createdAt,
      entries: pruneExpiredEntries(file.entries, new Date(options.createdAt)),
    });
    return entry;
  });
}

async function withCacheLock<T>(cachePath: string, fn: () => Promise<T>): Promise<T> {
  const previous = locks.get(cachePath) ?? Promise.resolve();
  let release: () => void = () => undefined;
  const current = new Promise<void>((resolve) => {
    release = resolve;
  });
  const chained = previous.then(() => current);
  locks.set(cachePath, chained);
  await previous;
  let releaseFileLock: (() => Promise<void>) | undefined;
  try {
    releaseFileLock = await acquireFileLock(cachePath);
    return await fn();
  } finally {
    if (releaseFileLock !== undefined) await releaseFileLock();
    release();
    if (locks.get(cachePath) === chained) locks.delete(cachePath);
  }
}

async function acquireFileLock(cachePath: string): Promise<() => Promise<void>> {
  const lockPath = `${cachePath}.lock`;
  for (let attempt = 0; attempt < 200; attempt += 1) {
    try {
      await mkdir(lockPath);
      return async () => {
        await rm(lockPath, { recursive: true, force: true });
      };
    } catch (error) {
      if (!isAlreadyExistsError(error)) throw error;
      await sleep(50);
    }
  }
  throw new Error(`Timed out waiting for root snapshot cache lock at ${lockPath}`);
}

async function sleep(ms: number): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, ms));
}

async function readCacheFile(
  cachePath: string,
  options: { tolerateInvalid: boolean } = { tolerateInvalid: true },
): Promise<RootSnapshotCacheFile> {
  let raw: unknown;
  try {
    raw = JSON.parse(await readFile(cachePath, "utf8")) as unknown;
  } catch (error) {
    if (isNotFoundError(error) || options.tolerateInvalid) return emptyCacheFile(new Date().toISOString());
    throw new Error(`Invalid root snapshot cache at ${cachePath}: ${error instanceof Error ? error.message : String(error)}`);
  }

  if (
    !isRecord(raw) ||
    raw.schemaVersion !== 1 ||
    !["sandbox_root_snapshot_cache", "modal_root_snapshot_cache"].includes(String(raw.kind)) ||
    !isRecord(raw.entries)
  ) {
    if (options.tolerateInvalid) return emptyCacheFile(new Date().toISOString());
    throw new Error(`Invalid root snapshot cache schema at ${cachePath}`);
  }

  const entries: Record<string, SandboxRootSnapshotCacheEntry> = {};
  for (const [key, value] of Object.entries(raw.entries)) {
    const entry = parseEntry(key, value);
    if (entry !== undefined) entries[key] = entry;
  }
  return {
    schemaVersion: 1,
    kind: "sandbox_root_snapshot_cache",
    updatedAt: typeof raw.updatedAt === "string" ? raw.updatedAt : new Date().toISOString(),
    entries,
  };
}

function parseEntry(key: string, value: unknown): SandboxRootSnapshotCacheEntry | undefined {
  if (!isRecord(value)) return undefined;
  if (
    value.schemaVersion !== 1 ||
    !["sandbox_root_snapshot_cache_entry", "modal_root_snapshot_cache_entry"].includes(String(value.kind))
  ) {
    return undefined;
  }
  if (value.key !== key || typeof value.rootSnapshotId !== "string" || typeof value.createdAt !== "string") return undefined;
  if (value.expiresAt !== null && typeof value.expiresAt !== "string") return undefined;
  if (value.ttlMs !== null && (typeof value.ttlMs !== "number" || !Number.isFinite(value.ttlMs))) return undefined;
  if (!isJsonObject(value.keyDetails)) return undefined;
  return {
    schemaVersion: 1,
    kind: "sandbox_root_snapshot_cache_entry",
    key,
    keyDetails: value.keyDetails,
    rootSnapshotId: value.rootSnapshotId,
    createdAt: value.createdAt,
    ttlMs: value.ttlMs,
    expiresAt: value.expiresAt,
  };
}

function emptyCacheFile(now: string): RootSnapshotCacheFile {
  return {
    schemaVersion: 1,
    kind: "sandbox_root_snapshot_cache",
    updatedAt: now,
    entries: {},
  };
}

function pruneExpiredEntries(
  entries: Record<string, SandboxRootSnapshotCacheEntry>,
  now: Date,
): Record<string, SandboxRootSnapshotCacheEntry> {
  return Object.fromEntries(
    Object.entries(entries).filter(([, entry]) => entry.expiresAt === null || Date.parse(entry.expiresAt) > now.getTime()),
  );
}

function expiresAt(createdAt: string, ttlMs: number | null): string | null {
  if (ttlMs === null) return null;
  return new Date(Date.parse(createdAt) + ttlMs).toISOString();
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isNotFoundError(error: unknown): boolean {
  return Boolean(error && typeof error === "object" && (error as { code?: unknown }).code === "ENOENT");
}

function isAlreadyExistsError(error: unknown): boolean {
  return Boolean(error && typeof error === "object" && (error as { code?: unknown }).code === "EEXIST");
}

function isJsonObject(value: unknown): value is JsonObject {
  return isRecord(value);
}
