import { copyFile, mkdir, readdir, rename } from "node:fs/promises";
import { dirname, join } from "node:path";

import type { SwebenchTaskRow } from "../swebench/swebench_rows.js";
import type { ModalSandboxConfig } from "../../modal/types.js";
import { DEFAULT_MODAL_APP } from "../../modal/defaults.js";
import {
  DEFAULT_SWEBENCH_SNAPSHOT_TTL_MS,
} from "../swebench/defaults.js";
import { DEFAULT_SANDBOX_SESSION_TIMEOUT_MS } from "../../sandbox/defaults.js";
import type { ProgressLogger } from "../../utils/progressLogger.js";
import { mapWithConcurrency } from "../../utils/concurrency.js";
import {
  DEFAULT_HARBOR_IMAGE_BUILD_CONCURRENCY,
  DEFAULT_HARBOR_TEST_TIMEOUT_MS,
  HARBOR_WORKDIR,
} from "./defaults.js";
import {
  downloadHarborTaskFiles,
  HARBOR_TASK_FILES,
  listHarborTaskIds,
  resolveHarborDatasetRevision,
} from "./harbor_hub.js";
import { ensureHarborImage } from "./harbor_image.js";
import {
  harborRow,
  localHarborRow,
  requiredHarborRow,
  type HarborTaskRow,
} from "./harbor_rows.js";
import { harborTestGrader, prepareHarborTaskBundle } from "./harbor_prepare.js";
import {
  buildRootSnapshotCache,
  rootSnapshotCachePath,
} from "../../sandbox/rootSnapshotCacheKey.js";
import type { PreparedTask } from "../../run/environments.js";
import { pathExists } from "../../storage/json.js";

/**
 * Pins the named tasks at the dataset's current revision, so resumes and
 * reruns download the exact bytes the run was created against.
 */
export async function harborDatasetRows(dataset: string, tasks: string[]): Promise<HarborTaskRow[]> {
  const revision = await resolveHarborDatasetRevision(dataset);
  const available = new Set(await listHarborTaskIds(dataset, revision));
  const missing = tasks.filter((task) => !available.has(task));
  if (missing.length > 0) {
    throw new Error(`Harbor dataset ${dataset}@${revision} has no tasks ${missing.join(", ")}`);
  }
  return tasks.map((task) => harborRow(task, dataset, revision));
}

/**
 * Every task directory under a local Harbor path, or the named ones, copied
 * into the run so later edits to the directory cannot change a run that
 * already started and the run resumes without it. Only HARBOR_TASK_FILES are
 * copied: a task's solution/ never enters the run.
 */
export async function localHarborRows(
  path: string,
  tasks: string[] | undefined,
  outDir: string,
): Promise<HarborTaskRow[]> {
  const directories = (await readdir(path, { withFileTypes: true }))
    .filter((entry) => entry.isDirectory() && !entry.name.startsWith("."))
    .map((entry) => entry.name)
    .sort();
  const selected = tasks ?? directories;
  const missing = selected.filter((task) => !directories.includes(task));
  if (missing.length > 0) throw new Error(`${path} has no task directories ${missing.join(", ")}`);
  if (selected.length === 0) throw new Error(`${path} contains no Harbor task directories`);
  const { rootDir } = harborResourceDirs(outDir);
  for (const task of selected) {
    for (const file of HARBOR_TASK_FILES) {
      const destination = join(rootDir, task, "source", file);
      await mkdir(dirname(destination), { recursive: true });
      // Runs only while the run is created, so every file is copied fresh:
      // leftovers from a failed earlier attempt are never pinned. Copy then
      // rename, so the destination is never half-written.
      await copyFile(join(path, task, file), `${destination}.copy`);
      await rename(`${destination}.copy`, destination);
    }
  }
  return selected.map(localHarborRow);
}

export function harborResourceDirs(outDir: string): { rootDir: string; imageCachePath: string } {
  const rootDir = join(outDir, "harbor");
  return { rootDir, imageCachePath: join(rootDir, "images.json") };
}

// Local tasks were copied in at run creation; dataset tasks download here.
async function harborSourceDir(row: HarborTaskRow, rootDir: string): Promise<string> {
  const sourceDir = join(rootDir, row.instance_id, "source");
  if ("_harbor_local" in row) return sourceDir;
  await downloadHarborTaskFiles({
    dataset: row._harbor_dataset,
    revision: row._harbor_revision,
    taskId: row.instance_id,
    destDir: sourceDir,
  });
  return sourceDir;
}

/**
 * Downloads task sources and builds every Harbor task's Modal image before
 * the sequential task loop starts, so image builds overlap each other instead
 * of stalling the run one group at a time. Idempotent across resumes.
 */
export async function ensureHarborTaskResources(options: {
  rows: SwebenchTaskRow[];
  outDir: string;
  logger: ProgressLogger;
  appName?: string | undefined;
  concurrency?: number | undefined;
}): Promise<void> {
  // Epochs repeat tasks; sources and images are prepared once per task.
  const harborRows = [
    ...new Map(
      options.rows
        .filter((row) => row["_task_source"] === "harbor")
        .map((row) => [String(row["instance_id"]), row] as const),
    ).values(),
  ];
  if (harborRows.length === 0) return;
  const { rootDir, imageCachePath } = harborResourceDirs(options.outDir);
  options.logger.update({
    phase: "preparing harbor tasks",
    lastEvent: `fetching ${harborRows.length} Harbor tasks and building images`,
  });
  await mapWithConcurrency(
    harborRows,
    options.concurrency ?? DEFAULT_HARBOR_IMAGE_BUILD_CONCURRENCY,
    async (untypedRow) => {
      const row = requiredHarborRow(untypedRow);
      const sourceDir = await harborSourceDir(row, rootDir);
      const imageId = await ensureHarborImage({
        taskId: row.instance_id,
        sourceDir,
        appName: options.appName ?? DEFAULT_MODAL_APP,
        cachePath: imageCachePath,
        onLog: (line) => options.logger.update({ lastEvent: line }),
      });
      options.logger.update({
        lastEvent: `harbor task ${row.instance_id} ready (${imageId})`,
      });
    },
  );
}

export async function prepareHarborTask(options: {
  row: SwebenchTaskRow;
  outDir: string;
  uploadExcludes: string[];
  logger: ProgressLogger;
  appendStatus: (record: Record<string, unknown>) => Promise<void>;
}): Promise<PreparedTask> {
  const row = requiredHarborRow(options.row);
  const { rootDir, imageCachePath } = harborResourceDirs(options.outDir);
  const sourceDir = await harborSourceDir(row, rootDir);
  const imageId = await ensureHarborImage({
    taskId: row.instance_id,
    sourceDir,
    appName: DEFAULT_MODAL_APP,
    cachePath: imageCachePath,
    onLog: (line) => options.logger.update({ lastEvent: line }),
  });
  const bundle = await prepareHarborTaskBundle({
    taskId: row.instance_id,
    sourceDir,
    preparedDir: join(options.outDir, "tasks", row.instance_id, "prepared"),
    imageId,
  });
  const modal: ModalSandboxConfig = {
    appName: DEFAULT_MODAL_APP,
    baseImage: imageId,
    timeoutMs: DEFAULT_SANDBOX_SESSION_TIMEOUT_MS,
    workdir: HARBOR_WORKDIR,
    snapshotTtlMs: DEFAULT_SWEBENCH_SNAPSHOT_TTL_MS,
  };
  const rootSnapshotCache = await buildSnapshotCacheOrWarn(bundle, modal, options);
  return {
    bundle,
    modal,
    setupCommands: [],
    rootSnapshotCache,
    gradeTest: harborTestGrader(),
    testTimeoutMs: DEFAULT_HARBOR_TEST_TIMEOUT_MS,
  };
}

async function buildSnapshotCacheOrWarn(
  bundle: PreparedTask["bundle"],
  modal: ModalSandboxConfig,
  options: {
    outDir: string;
    uploadExcludes: string[];
    logger: ProgressLogger;
    appendStatus: (record: Record<string, unknown>) => Promise<void>;
  },
): Promise<PreparedTask["rootSnapshotCache"]> {
  try {
    return await buildRootSnapshotCache({
      cachePath: rootSnapshotCachePath(options.outDir),
      task: bundle.task,
      workingDir: bundle.repoDir,
      message: bundle.prompt,
      modal,
      setupCommands: [],
      setupMetadata: undefined,
      uploadExcludes: options.uploadExcludes,
    });
  } catch (error) {
    options.logger.warn("Snapshot cache disabled for Harbor task", {
      taskId: bundle.id,
      cause: error instanceof Error ? error.message : String(error),
    });
    await options.appendStatus({
      event: "snapshot_cache_disabled",
      taskId: bundle.id,
      reason: "key_construction_failed",
    });
    return undefined;
  }
}
