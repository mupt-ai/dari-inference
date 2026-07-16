import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { numberFlag, stringListFlag, stringValueFlag, type Flags } from "../args.js";
import { uniqueStrings } from "../../adapters/swebench/swebench_rows.js";

export const SNAPSHOT_CACHE_FILE = ".swebench-snapshot-cache.json";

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
