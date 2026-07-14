import { existsSync } from "node:fs";
import { join } from "node:path";
import type { ModalSandboxConfig } from "../../modal/types.js";
import type { SandboxRootSnapshotCacheOptions, SandboxTestResult } from "../../agent/types.js";
import { loadTaskBundle, type ResolvedTaskBundle } from "../../tasks/bundle.js";
import { formatErrorForLog, type ProgressLogger } from "../../utils/progressLogger.js";
import { buildDefaultSwebenchTestCommand, prepareSwebenchTaskBundle } from "./prepare-task.js";
import { parseOfficialSwebenchEvalResult } from "../../adapters/swebench/swebench_harness.js";
import { readTaskRowFromFile, requiredRowString, type SwebenchTaskRow } from "../../adapters/swebench/swebench_rows.js";
import type { SandboxProvider } from "../collect/types.js";
import type { BaselineBatchTask, BaselineBatchTaskContext, PreparedBaselineTask } from "../collect/baseline-batch.js";
import { preparedBundleMatchesTaskSetup, resolveTaskSetup, setupFingerprintForTaskSetup } from "./setup.js";
import { buildSwebenchRootSnapshotCache } from "./snapshot-cache.js";
import { pruneScratchArtifacts, type ScratchPruneScope } from "../../adapters/swebench/scratch_pruning.js";

export interface SwebenchBaselineTaskOptions {
  row: SwebenchTaskRow;
  index: number;
  outDir: string;
  sandboxProvider: SandboxProvider;
  modal: ModalSandboxConfig;
  uploadExcludes: string[];
  snapshotCacheEnabled: boolean;
  snapshotCachePath: string;
  setupOnly: boolean;
}

export function swebenchBaselineTask(options: SwebenchBaselineTaskOptions): BaselineBatchTask {
  const instanceId = requiredRowString(options.row, "instance_id");
  const taskRoot = join(options.outDir, "tasks", instanceId);
  const preparedDir = join(taskRoot, "prepared");
  const resultDir = join(taskRoot, "result");

  return {
    taskId: instanceId,
    index: options.index,
    prepare: async (context: BaselineBatchTaskContext): Promise<PreparedBaselineTask> => {
      const taskSetup = resolveTaskSetup(options.row, options.modal, options.sandboxProvider);
      const bundle = await prepareOrReuseBundle({
        row: options.row,
        instanceId,
        preparedDir,
        taskSetup,
        setupOnly: options.setupOnly,
        context,
      });
      const rootSnapshotCache = options.snapshotCacheEnabled
        ? await maybeBuildSnapshotCache({
            cachePath: options.snapshotCachePath,
            bundle,
            sandboxProvider: options.sandboxProvider,
            modal: taskSetup.modal,
            setupCommands: taskSetup.setupCommands,
            uploadExcludes: options.uploadExcludes,
            logger: context.logger,
            appendStatus: context.appendStatus,
            instanceId,
            index: options.index,
          })
        : undefined;
      return {
        bundle,
        modal: taskSetup.modal,
        setupCommands: taskSetup.setupCommands,
        setupFingerprint: setupFingerprintForTaskSetup(taskSetup),
        rootSnapshotCache,
        pruneScratch: async () => await pruneScratchArtifacts({ preparedDir, resultDir, scope: "adapter_scratch" }),
        gradeTest: officialSwebenchTestGrader(options.row),
        bundlePath: join("tasks", instanceId, "prepared", "task-bundle.json"),
      };
    },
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

export async function swebenchRowForForkTask(runDir: string, taskId: string): Promise<SwebenchTaskRow> {
  const oraclePath = join(runDir, "tasks", taskId, "prepared", "oracle-task.json");
  if (!existsSync(oraclePath)) {
    throw new Error(`Missing ${oraclePath}; the oracle row is required for official verifier grading`);
  }
  return await readTaskRowFromFile(oraclePath, taskId);
}

export async function pruneSwebenchTaskScratch(runDir: string, taskId: string, scope: ScratchPruneScope): Promise<{ removedPaths: string[] }> {
  const taskRoot = join(runDir, "tasks", taskId);
  return await pruneScratchArtifacts({ preparedDir: join(taskRoot, "prepared"), resultDir: join(taskRoot, "result"), scope });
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
  setupOnly: boolean;
  context: BaselineBatchTaskContext;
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
        setupOnly: options.setupOnly,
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
  setupOnly: boolean;
  expectedVerifyScript?: ((row: SwebenchTaskRow) => Promise<string>) | undefined;
}): Promise<PreparedBundleReuseDecision> {
  if (!preparedBundleMatchesTaskSetup(options.candidateBundle, options.taskSetup)) {
    return { canReuse: false, reason: "runtime_mismatch" };
  }
  if (options.setupOnly) return { canReuse: true };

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
  sandboxProvider: SandboxProvider;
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
      sandboxProvider: options.sandboxProvider,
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
