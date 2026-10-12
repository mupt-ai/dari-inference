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
import type { SandboxRunOptions } from "../agent/types.js";
import type { EnvironmentConfig, SandboxProvider } from "../config.js";
import { DEFAULT_MODAL_APP } from "../modal/defaults.js";
import type { ModalSandboxConfig } from "../modal/types.js";
import { DEFAULT_SANDBOX_SESSION_TIMEOUT_MS } from "../sandbox/defaults.js";
import { rootSnapshotCachePath } from "../sandbox/rootSnapshotCacheKey.js";
import type { ProgressLogger } from "../utils/progressLogger.js";

// The task-specific part of a sandbox run: what the agent sees, where it
// runs, and how the result is graded.
export type PreparedTask = Pick<
  SandboxRunOptions,
  | "task"
  | "message"
  | "instructions"
  | "workingDir"
  | "setupCommands"
  | "startCommands"
  | "agentUser"
  | "mcpServers"
  | "rootSnapshotCache"
  | "testCommand"
  | "testFiles"
  | "gradeTest"
  | "verify"
> & { modal: ModalSandboxConfig };

/**
 * One row per task, environments interleaved round-robin in config order so
 * no environment is bunched at one end of the run.
 */
export async function taskRowsForEnvironments(
  environments: readonly EnvironmentConfig[],
  outDir: string,
  seed: number,
): Promise<SwebenchTaskRow[]> {
  const perEnvironment: SwebenchTaskRow[][] = [];
  for (const environment of environments) {
    perEnvironment.push(await environmentRows(environment, outDir, seed));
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
  seed: number,
): Promise<SwebenchTaskRow[]> {
  if (environment.kind === "swebench") {
    return await fetchTaskRowsByInstanceIdFromHf({
      dataset: DEFAULT_DATASET,
      config: DEFAULT_CONFIG,
      split: DEFAULT_SPLIT,
      instanceIds: environment.instances,
    });
  }
  const selection = {
    tasks: environment.tasks,
    count: environment.count,
    startCommand: environment.startCommand,
    seed,
  };
  if ("path" in environment) return await localHarborRows(environment.path, selection, outDir);
  return await harborDatasetRows(environment.dataset, selection);
}

export async function prepareTask(args: {
  row: SwebenchTaskRow;
  index: number;
  outDir: string;
  sandbox: SandboxProvider;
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
