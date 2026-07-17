import { randomUUID } from "node:crypto";
import { access, mkdir, rename, rm, writeFile } from "node:fs/promises";
import { basename, dirname, join } from "node:path";

import type { JsonObject } from "../types.js";
import type { GrpoEvalCatalogSnapshot } from "./evalPermutation.js";

export interface GrpoEvalArtifactPaths {
  snapshotPath: string;
  groupsPath: string;
}

export async function writeGrpoEvalArtifacts(args: {
  outDir: string;
  snapshot: GrpoEvalCatalogSnapshot;
  groups: readonly JsonObject[];
}): Promise<GrpoEvalArtifactPaths> {
  const snapshotContents = `${JSON.stringify(args.snapshot, null, 2)}\n`;
  const groupsContents = `${args.groups.map((group) => JSON.stringify(group)).join("\n")}\n`;
  if (await pathExists(args.outDir)) {
    throw new Error(`GRPO eval output directory already exists: ${args.outDir}`);
  }

  const parentDir = dirname(args.outDir);
  const stagingDir = join(
    parentDir,
    `.${basename(args.outDir)}.${process.pid}.${randomUUID()}.tmp`,
  );
  await mkdir(parentDir, { recursive: true });
  await mkdir(stagingDir);
  try {
    await Promise.all([
      writeFile(join(stagingDir, "public-eval-catalog.json"), snapshotContents, "utf8"),
      writeFile(join(stagingDir, "eval-groups.jsonl"), groupsContents, "utf8"),
    ]);
    await rename(stagingDir, args.outDir);
  } finally {
    await rm(stagingDir, { force: true, recursive: true });
  }

  return {
    snapshotPath: join(args.outDir, "public-eval-catalog.json"),
    groupsPath: join(args.outDir, "eval-groups.jsonl"),
  };
}

async function pathExists(path: string): Promise<boolean> {
  try {
    await access(path);
    return true;
  } catch (error) {
    if (
      typeof error === "object" &&
      error !== null &&
      "code" in error &&
      error.code === "ENOENT"
    ) {
      return false;
    }
    throw error;
  }
}
