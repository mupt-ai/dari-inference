// Environments are where tasks come from. Each one expands to frozen task rows
// at launch and prepares a sandbox-ready task (image, repo, prompt, verifier)
// when its group runs.
import { isHarborRow } from "../adapters/harbor/harbor_rows.js";
import {
  harborDatasetRows,
  localHarborRows,
  prepareHarborTask,
} from "../adapters/harbor/harbor_tasks.js";
import {
  DEFAULT_CONFIG,
  DEFAULT_DATASET,
  DEFAULT_SPLIT,
  DEFAULT_SWEBENCH_SNAPSHOT_TTL_MS,
} from "../adapters/swebench/defaults.js";
import {
  fetchTaskRowsByInstanceIdFromHf,
  type SwebenchTaskRow,
} from "../adapters/swebench/swebench_rows.js";
import { OFFICIAL_SWEBENCH_INSTANCE_WORKDIR } from "../adapters/swebench/swebench_setup.js";
import { prepareSwebenchTask } from "../adapters/swebench/swebench_task.js";
import type { SandboxRootSnapshotCacheOptions, SandboxTestResult } from "../agent/types.js";
import type { EnvironmentConfig } from "../config.js";
import { DEFAULT_MODAL_APP } from "../modal/defaults.js";
import type { ModalSandboxConfig } from "../modal/types.js";
import { DEFAULT_SANDBOX_SESSION_TIMEOUT_MS } from "../sandbox/defaults.js";
import { rootSnapshotCachePath } from "../sandbox/rootSnapshotCacheKey.js";
import type { ResolvedTaskBundle } from "../tasks/bundle.js";
import type { ProgressLogger } from "../utils/progressLogger.js";

export interface PreparedTask {
  bundle: ResolvedTaskBundle;
  modal: ModalSandboxConfig;
  setupCommands: string[];
  rootSnapshotCache?: SandboxRootSnapshotCacheOptions | undefined;
  gradeTest: (result: SandboxTestResult) => Promise<boolean>;
  // Task sources with slow official verifiers override the SWE-bench default.
  testTimeoutMs?: number | undefined;
}

/**
 * One row per task, environments interleaved round-robin in config order so
 * no environment is bunched at one end of the run.
 */
export async function taskRowsForEnvironments(
  environments: readonly EnvironmentConfig[],
  outDir: string,
): Promise<SwebenchTaskRow[]> {
  const perEnvironment: SwebenchTaskRow[][] = [];
  for (const environment of environments) {
    perEnvironment.push(await environmentRows(environment, outDir));
  }
  const rows: SwebenchTaskRow[] = [];
  const longest = Math.max(...perEnvironment.map((entries) => entries.length));
  for (let index = 0; index < longest; index += 1) {
    for (const entries of perEnvironment) {
      const row = entries[index];
      if (row !== undefined) rows.push(row);
    }
  }
  const ids = rows.map((row) => String(row["instance_id"]));
  const duplicate = ids.find((id, index) => ids.indexOf(id) !== index);
  if (duplicate !== undefined) throw new Error(`Task ${duplicate} appears in two environments`);
  return rows;
}

async function environmentRows(
  environment: EnvironmentConfig,
  outDir: string,
): Promise<SwebenchTaskRow[]> {
  if (environment.kind === "swebench") {
    return await fetchTaskRowsByInstanceIdFromHf({
      dataset: DEFAULT_DATASET,
      config: DEFAULT_CONFIG,
      split: DEFAULT_SPLIT,
      instanceIds: environment.instances,
    });
  }
  if ("path" in environment) {
    return await localHarborRows(environment.path, environment.tasks, outDir);
  }
  return await harborDatasetRows(environment.dataset, environment.tasks);
}

export async function prepareTask(args: {
  row: SwebenchTaskRow;
  index: number;
  outDir: string;
  uploadExcludes: string[];
  logger: ProgressLogger;
  appendStatus: (record: Record<string, unknown>) => Promise<void>;
}): Promise<PreparedTask> {
  if (isHarborRow(args.row)) return await prepareHarborTask(args);
  return await prepareSwebenchTask({
    ...args,
    modal: {
      appName: DEFAULT_MODAL_APP,
      // Replaced by the task's official per-instance image.
      baseImage: "official-swebench-image-per-task",
      timeoutMs: DEFAULT_SANDBOX_SESSION_TIMEOUT_MS,
      workdir: OFFICIAL_SWEBENCH_INSTANCE_WORKDIR,
      snapshotTtlMs: DEFAULT_SWEBENCH_SNAPSHOT_TTL_MS,
    },
    snapshotCachePath: rootSnapshotCachePath(args.outDir),
  });
}
