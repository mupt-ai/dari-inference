import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { numberFlag, stringListFlag, stringValueFlag, type Flags } from "../args.js";
import {
  DEFAULT_BASE_SNAPSHOT_HEARTBEAT_INTERVAL_MS,
  DEFAULT_BASE_SNAPSHOT_STALE_WARNING_MS,
} from "../../sandbox/defaults.js";
import { parseSandboxProvider, type SandboxProvider } from "../../sandbox/providers.js";
import { DEFAULT_TASK_CONCURRENCY } from "../../adapters/swebench/defaults.js";
import type { SetupProgressConfig } from "../collect/types.js";
import { uniqueStrings } from "../../adapters/swebench/swebench_rows.js";

export { DEFAULT_SANDBOX_PROVIDER } from "../../sandbox/defaults.js";
export { DEFAULT_TASK_CONCURRENCY } from "../../adapters/swebench/defaults.js";
export type { SandboxProvider } from "../../sandbox/providers.js";
export type { SetupProgressConfig } from "../collect/types.js";
export const SNAPSHOT_CACHE_FILE = ".swebench-snapshot-cache.json";

export interface SetupPlan {
  mode: "official_swebench_image";
}

export interface RowSelection {
  instanceIds: string[];
  offset: number;
  limit: number;
}

export async function rowSelectionForFlags(flags: Flags): Promise<RowSelection> {
  const instanceIds = uniqueStrings([...stringListFlag(flags, "instance-id"), ...(await instanceIdsFromFile(flags))]);
  const offset = nonNegativeIntegerFlag(flags, "offset") ?? 0;
  const limit = nonNegativeIntegerFlag(flags, "limit") ?? (instanceIds.length > 0 ? instanceIds.length : 1);
  return { instanceIds, offset, limit };
}

export function setupPlan(): SetupPlan {
  return { mode: "official_swebench_image" };
}

export function taskConcurrencyForFlags(flags: Flags): number {
  return positiveIntegerFlag(flags, "task-concurrency") ?? DEFAULT_TASK_CONCURRENCY;
}

export function setupProgressConfig(): SetupProgressConfig {
  return {
    heartbeatIntervalMs: DEFAULT_BASE_SNAPSHOT_HEARTBEAT_INTERVAL_MS,
    staleWarningMs: DEFAULT_BASE_SNAPSHOT_STALE_WARNING_MS,
  };
}

export function sandboxProviderForFlags(flags: Flags): SandboxProvider {
  return parseSandboxProvider(stringValueFlag(flags, "sandbox-provider"));
}

export function swebenchSnapshotCachePath(outDir: string): string {
  return join(outDir, SNAPSHOT_CACHE_FILE);
}

async function instanceIdsFromFile(flags: Flags): Promise<string[]> {
  const path = stringValueFlag(flags, "instances-file");
  if (!path) return [];
  const text = await readFile(path, "utf8");
  return text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line && !line.startsWith("#"));
}

function nonNegativeIntegerFlag(flags: Flags, name: string): number | undefined {
  const value = numberFlag(flags, name);
  if (value === undefined) return undefined;
  if (!Number.isInteger(value) || value < 0) throw new Error(`--${name} must be a non-negative integer`);
  return value;
}

export function positiveIntegerFlag(flags: Flags, name: string): number | undefined {
  const value = numberFlag(flags, name);
  if (value === undefined) return undefined;
  if (!Number.isInteger(value) || value <= 0) throw new Error(`--${name} must be a positive integer`);
  return value;
}
