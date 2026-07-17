import { existsSync } from "node:fs";
import { rm } from "node:fs/promises";
import { join } from "node:path";
import { RESULT_CONTEXTS_DIR, RESULT_DEBUG_DIR } from "../../agent/treeArtifacts.js";

const LEGACY_DATASET_DIR = "dataset";

export type ScratchPruneScope = "adapter_scratch" | "full";

export interface PruneScratchArtifactsResult {
  schemaVersion: 1;
  kind: "swebench_scratch_prune_result";
  scope: ScratchPruneScope;
  removedPaths: string[];
  keptPaths: string[];
}

/**
 * "adapter_scratch" removes only the prepared repo checkout; result/debug is
 * preserved because fork planning restores baseline steps from the per-turn
 * trace artifacts, and prepared/oracle-task.json is preserved because official
 * verifier grading and reverify need the SWE-bench row. "full" additionally
 * removes result/debug and is only safe once no more fork passes are planned.
 */
export async function pruneScratchArtifacts(options: {
  preparedDir: string;
  resultDir: string;
  scope?: ScratchPruneScope | undefined;
}): Promise<PruneScratchArtifactsResult> {
  const scope = options.scope ?? "adapter_scratch";
  const targets = [
    join(options.preparedDir, "repo"),
    ...(scope === "full" ? [join(options.resultDir, RESULT_DEBUG_DIR)] : []),
    join(options.resultDir, LEGACY_DATASET_DIR),
  ];
  const removedPaths: string[] = [];
  for (const target of targets) {
    if (!existsSync(target)) continue;
    await rm(target, { recursive: true, force: true });
    removedPaths.push(target);
  }
  return {
    schemaVersion: 1,
    kind: "swebench_scratch_prune_result",
    scope,
    removedPaths,
    keptPaths: [
      join(options.preparedDir, "oracle-task.json"),
      join(options.resultDir, RESULT_CONTEXTS_DIR),
      join(options.resultDir, "manifest.json"),
      join(options.resultDir, "turns.jsonl"),
      join(options.resultDir, "paths.jsonl"),
      join(options.resultDir, "decisions.jsonl"),
      join(options.resultDir, "status.json"),
      ...(scope === "full" ? [] : [join(options.resultDir, RESULT_DEBUG_DIR)]),
    ],
  };
}

export function pruneResultForLog(result: PruneScratchArtifactsResult): Record<string, unknown> {
  return {
    scope: result.scope,
    removedPathCount: result.removedPaths.length,
    keptPathCount: result.keptPaths.length,
  };
}
