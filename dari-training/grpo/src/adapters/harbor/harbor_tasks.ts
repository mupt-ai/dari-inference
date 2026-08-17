import { join } from "node:path";

import type { SwebenchTaskRow } from "../swebench/swebench_rows.js";
import type { ModalSandboxConfig } from "../../modal/types.js";
import { DEFAULT_MODAL_APP } from "../../modal/defaults.js";
import {
  DEFAULT_SWEBENCH_SNAPSHOT_TTL_MS,
} from "../swebench/defaults.js";
import { DEFAULT_SANDBOX_SESSION_TIMEOUT_MS } from "../../sandbox/defaults.js";
import type { ProgressLogger } from "../../utils/progressLogger.js";
import { mapWithConcurrency } from "../../utils/concurrency.js";
import { createRng, sampleWithoutReplacement } from "../../utils/random.js";
import {
  DEFAULT_HARBOR_IMAGE_BUILD_CONCURRENCY,
  DEFAULT_HARBOR_TEST_TIMEOUT_MS,
  HARBOR_WORKDIR,
} from "./defaults.js";
import {
  downloadHarborTaskFiles,
  listHarborTaskIds,
  resolveHarborDatasetRevision,
} from "./harbor_hub.js";
import { ensureHarborImage } from "./harbor_image.js";
import { harborRow, requiredHarborRow, type HarborTaskRow } from "./harbor_rows.js";
import { harborTestGrader, prepareHarborTaskBundle } from "./harbor_prepare.js";
import { buildSwebenchRootSnapshotCache } from "../../cli/swebench/snapshot-cache.js";
import { swebenchSnapshotCachePath } from "../../cli/swebench/flags.js";
import type { PreparedSwebenchTask } from "../../cli/swebench/task-runner.js";

/**
 * Freezes a seeded sample of Harbor tasks at the dataset's current revision.
 * The revision is pinned into every row so resumes and reruns download the
 * exact bytes the run was selected against.
 */
export async function selectHarborTaskRows(options: {
  dataset: string;
  count: number;
  seed: number;
}): Promise<HarborTaskRow[]> {
  const revision = await resolveHarborDatasetRevision(options.dataset);
  const taskIds = await listHarborTaskIds(options.dataset, revision);
  if (taskIds.length < options.count) {
    throw new Error(
      `Requested ${options.count} Harbor tasks but ${options.dataset} has only ${taskIds.length}`,
    );
  }
  const selected = sampleWithoutReplacement(taskIds, options.count, createRng(options.seed));
  return selected.map((taskId) => harborRow(taskId, options.dataset, revision));
}

/**
 * Deterministic proportional interleave so neither task source is bunched at
 * one end of the run: each list keeps its own order and lands at evenly
 * spaced fractional positions.
 */
export function interleaveTaskRows(
  primary: SwebenchTaskRow[],
  secondary: SwebenchTaskRow[],
): SwebenchTaskRow[] {
  const positioned = [
    ...primary.map((row, index) => ({ row, at: (index + 0.5) / Math.max(primary.length, 1), tie: 0 })),
    ...secondary.map((row, index) => ({ row, at: (index + 0.5) / Math.max(secondary.length, 1), tie: 1 })),
  ];
  return positioned
    .sort((a, b) => a.at - b.at || a.tie - b.tie)
    .map((entry) => entry.row);
}

export function harborResourceDirs(outDir: string): { rootDir: string; imageCachePath: string } {
  const rootDir = join(outDir, "harbor");
  return { rootDir, imageCachePath: join(rootDir, "images.json") };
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
  // Multi-set runs repeat each task once per assigned candidate set; sources
  // and images are set-independent, so prepare each task exactly once.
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
      const sourceDir = join(rootDir, row.instance_id, "source");
      await downloadHarborTaskFiles({
        dataset: row._harbor_dataset,
        revision: row._harbor_revision,
        taskId: row.instance_id,
        destDir: sourceDir,
      });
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
}): Promise<PreparedSwebenchTask> {
  const row = requiredHarborRow(options.row);
  const { rootDir, imageCachePath } = harborResourceDirs(options.outDir);
  const sourceDir = join(rootDir, row.instance_id, "source");
  await downloadHarborTaskFiles({
    dataset: row._harbor_dataset,
    revision: row._harbor_revision,
    taskId: row.instance_id,
    destDir: sourceDir,
  });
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
  bundle: PreparedSwebenchTask["bundle"],
  modal: ModalSandboxConfig,
  options: {
    outDir: string;
    uploadExcludes: string[];
    logger: ProgressLogger;
    appendStatus: (record: Record<string, unknown>) => Promise<void>;
  },
): Promise<PreparedSwebenchTask["rootSnapshotCache"]> {
  try {
    return await buildSwebenchRootSnapshotCache({
      cachePath: swebenchSnapshotCachePath(options.outDir),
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
