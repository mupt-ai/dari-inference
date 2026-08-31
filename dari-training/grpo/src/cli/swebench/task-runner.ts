import { existsSync } from "node:fs";
import { join } from "node:path";
import type { ModalSandboxConfig } from "../../modal/types.js";
import type { SandboxRootSnapshotCacheOptions, SandboxTestResult } from "../../agent/types.js";
import { loadTaskBundle, type ResolvedTaskBundle } from "../../tasks/bundle.js";
import { formatErrorForLog, type ProgressLogger } from "../../utils/progressLogger.js";
import { buildDefaultSwebenchTestCommand, prepareSwebenchTaskBundle } from "./prepare-task.js";
import { parseOfficialSwebenchEvalResult } from "../../adapters/swebench/swebench_harness.js";
import { requiredRowString, type SwebenchTaskRow } from "../../adapters/swebench/swebench_rows.js";
import { preparedBundleMatchesTaskSetup, resolveTaskSetup } from "./setup.js";
import { buildSwebenchRootSnapshotCache } from "./snapshot-cache.js";

export interface PrepareSwebenchTaskOptions {
  row: SwebenchTaskRow;
  index: number;
  outDir: string;
  modal: ModalSandboxConfig;
  uploadExcludes: string[];
  snapshotCachePath: string;
  logger: ProgressLogger;
  appendStatus: (record: Record<string, unknown>) => Promise<void>;
}

export interface PreparedSwebenchTask {
  bundle: ResolvedTaskBundle;
  modal: ModalSandboxConfig;
  setupCommands: string[];
  rootSnapshotCache?: SandboxRootSnapshotCacheOptions | undefined;
  gradeTest: (result: SandboxTestResult) => Promise<boolean>;
  // Task sources with slow official verifiers override the SWE-bench default.
  testTimeoutMs?: number | undefined;
}

interface SwebenchTaskPreparationContext {
  taskLabel: string;
  logger: ProgressLogger;
  appendStatus: (record: Record<string, unknown>) => Promise<void>;
}

export async function prepareSwebenchTask(
  options: PrepareSwebenchTaskOptions,
): Promise<PreparedSwebenchTask> {
  const instanceId = requiredRowString(options.row, "instance_id");
  const taskRoot = join(options.outDir, "tasks", instanceId);
  const preparedDir = join(taskRoot, "prepared");
  const taskSetup = resolveTaskSetup(options.row, options.modal);
  const context: SwebenchTaskPreparationContext = {
    taskLabel: `${options.index + 1}`,
    logger: options.logger,
    appendStatus: options.appendStatus,
  };
  const bundle = await prepareOrReuseBundle({
    row: options.row,
    instanceId,
    preparedDir,
    taskSetup,
    context,
  });
  const rootSnapshotCache = await maybeBuildSnapshotCache({
    cachePath: options.snapshotCachePath,
    bundle,
    modal: taskSetup.modal,
    setupCommands: taskSetup.setupCommands,
    uploadExcludes: options.uploadExcludes,
    logger: options.logger,
    appendStatus: options.appendStatus,
    instanceId,
    index: options.index,
  });
  return {
    bundle,
    modal: taskSetup.modal,
    setupCommands: taskSetup.setupCommands,
    rootSnapshotCache,
    gradeTest: officialSwebenchTestGrader(options.row),
  };
}

/**
 * Grades a verifier transcript with the official SWE-bench log grader. The
 * eval script's exit code is unreliable (scripts end with cleanup commands),
 * so `resolved` from the official report is the only trusted verdict. A log
 * with no recognizable test output throws so the row becomes test_error
 * instead of an unproven label.
 */
export function officialSwebenchTestGrader(row: SwebenchTaskRow): (result: SandboxTestResult) => Promise<boolean> {
  return async (result) => {
    const graded = await parseOfficialSwebenchEvalResult({ row, stdout: result.stdout, stderr: result.stderr });
    if (!graded.found) {
      throw new Error(`Official SWE-bench grader found no test output in the verifier log (resolution ${graded.resolution})`);
    }
    return graded.resolved;
  };
}

export interface PreparedBundleReuseDecision {
  canReuse: boolean;
  reason?: "bundle_load_failed" | "runtime_mismatch" | "verify_script_mismatch" | "verify_script_check_failed" | undefined;
  cause?: string | undefined;
}

async function prepareOrReuseBundle(options: {
  row: SwebenchTaskRow;
  instanceId: string;
  preparedDir: string;
  taskSetup: ReturnType<typeof resolveTaskSetup>;
  context: SwebenchTaskPreparationContext;
}): Promise<ResolvedTaskBundle> {
  const { context, instanceId, preparedDir } = options;
  const manifestPath = join(preparedDir, "task-bundle.json");
  const repoDir = join(preparedDir, "repo");
  if (existsSync(manifestPath) && existsSync(repoDir)) {
    let candidateBundle: ResolvedTaskBundle | undefined;
    try {
      candidateBundle = await loadTaskBundle(manifestPath);
    } catch (error) {
      const cause = formatErrorForLog(error, { verbose: false });
      context.logger.warn("Prepared SWE-bench task bundle is unreadable; rebuilding", { task: context.taskLabel, taskId: instanceId, preparedDir, cause });
      await context.appendStatus({ event: "prepared_bundle_stale", taskId: instanceId, preparedDir, reason: "bundle_load_failed", cause });
    }
    if (candidateBundle !== undefined) {
      const reuseDecision = await preparedBundleReuseDecision({
        candidateBundle,
        row: options.row,
        taskSetup: options.taskSetup,
      });
      if (reuseDecision.canReuse) {
        context.logger.info("Reused prepared SWE-bench task bundle", { task: context.taskLabel, taskId: instanceId, preparedDir });
        return candidateBundle;
      }
      const reason = reuseDecision.reason ?? "verify_script_mismatch";
      context.logger.warn("Prepared SWE-bench task bundle is stale; rebuilding", {
        task: context.taskLabel,
        taskId: instanceId,
        preparedDir,
        reason,
        ...(reuseDecision.cause === undefined ? {} : { cause: reuseDecision.cause }),
      });
      await context.appendStatus({
        event: "prepared_bundle_stale",
        taskId: instanceId,
        preparedDir,
        reason,
        ...(reuseDecision.cause === undefined ? {} : { cause: reuseDecision.cause }),
      });
    }
  }

  context.logger.phase("preparing task", `fetching/preparing task ${instanceId}`, { task: context.taskLabel, taskId: instanceId, preparedDir });
  const prepared = await prepareSwebenchTaskBundle({
    row: options.row,
    outDir: preparedDir,
    force: existsSync(preparedDir),
    writeOracle: true,
    setupCommands: options.taskSetup.setupCommands,
    noSetup: true,
    runtimeImage: options.taskSetup.modal.baseImage,
    workdirInSandbox: options.taskSetup.modal.workdir,
  });
  context.logger.info("Prepared SWE-bench task bundle", {
    task: context.taskLabel,
    taskId: instanceId,
    preparedDir,
    testTargetCount: prepared.testTargets.length,
    testCommandSource: prepared.testCommandSource,
  });
  return await loadTaskBundle(prepared.manifestPath);
}

export async function preparedBundleReuseDecision(options: {
  candidateBundle: ResolvedTaskBundle;
  row: SwebenchTaskRow;
  taskSetup: ReturnType<typeof resolveTaskSetup>;
  expectedVerifyScript?: ((row: SwebenchTaskRow) => Promise<string>) | undefined;
}): Promise<PreparedBundleReuseDecision> {
  if (!preparedBundleMatchesTaskSetup(options.candidateBundle, options.taskSetup)) {
    return { canReuse: false, reason: "runtime_mismatch" };
  }
  try {
    const expectedVerifyScript = await (options.expectedVerifyScript ?? expectedPreparedVerifyScript)(options.row);
    return options.candidateBundle.verifyScript === expectedVerifyScript ? { canReuse: true } : { canReuse: false, reason: "verify_script_mismatch" };
  } catch (error) {
    return {
      canReuse: false,
      reason: "verify_script_check_failed",
      cause: formatErrorForLog(error, { verbose: false }),
    };
  }
}

async function expectedPreparedVerifyScript(row: SwebenchTaskRow): Promise<string> {
  return (await buildDefaultSwebenchTestCommand(row)).command;
}

async function maybeBuildSnapshotCache(options: {
  cachePath: string;
  bundle: ResolvedTaskBundle;
  modal: ModalSandboxConfig;
  setupCommands: string[];
  uploadExcludes: string[];
  logger: ProgressLogger;
  appendStatus: (record: Record<string, unknown>) => Promise<void>;
  instanceId: string;
  index: number;
}): Promise<SandboxRootSnapshotCacheOptions | undefined> {
  try {
    return await buildSwebenchRootSnapshotCache({
      cachePath: options.cachePath,
      task: options.bundle.task,
      workingDir: options.bundle.repoDir,
      message: options.bundle.prompt,
      modal: options.modal,
      setupCommands: options.setupCommands,
      setupMetadata: undefined,
      uploadExcludes: options.uploadExcludes,
    });
  } catch (error) {
    const cause = formatErrorForLog(error, { verbose: false });
    options.logger.warn("Snapshot cache disabled for task because cache key construction failed", {
      taskId: options.instanceId,
      cause,
    });
    await options.appendStatus({
      event: "snapshot_cache_disabled",
      taskId: options.instanceId,
      index: options.index,
      reason: "key_construction_failed",
      cause,
    });
    return undefined;
  }
}
