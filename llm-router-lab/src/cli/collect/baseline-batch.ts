import { mkdir } from "node:fs/promises";
import { join } from "node:path";
import type { ModalSandboxConfig } from "../../modal/types.js";
import type { SandboxBaselineResult, SandboxRootSnapshotCacheOptions, SandboxTestResult } from "../../agent/types.js";
import type { ModelRef, SerializedError } from "../../types.js";
import type { ResolvedTaskBundle } from "../../tasks/bundle.js";
import { appendJsonl, writeJson } from "../../storage/jsonl.js";
import { hashJson } from "../../utils/hash.js";
import { nowIso } from "../../utils/time.js";
import { formatErrorForLog, type ProgressLogger } from "../../utils/progressLogger.js";
import { AsyncMutex, mapWithConcurrency } from "../../utils/concurrency.js";
import { collectProviderBaseline } from "../sandbox-flags.js";
import { modelForLog } from "./progress.js";
import type { SandboxProvider, SetupProgressConfig } from "./types.js";
import { createRunProgressHandler, createSetupOnlyProgressHandler } from "./progress.js";
import {
  TASK_STATUS_FILE,
  formatUnresolvedTrajectoryFailures,
  hasTreeResultArtifacts,
  knownTaskResults,
  loadExistingCompletedTask,
  readCompletedTaskMode,
  readUnresolvedTrajectoryFailures,
  removeTaskCompletionMarkers,
  resultCounts,
  shouldResumeExistingTrajectoryArtifacts,
  shouldWriteSetupOnlyCompletionMarker,
  writeCompletedTaskResult,
  writeTaskErrorArtifact,
  type BatchTaskResult,
} from "./task-state.js";
import { runSetupOnlyValidation } from "./setup-only.js";
import { serializeErrorForArtifact } from "./errors.js";
import {
  batchSummaryParts,
  writeBatchSummaryFromParts,
  type BatchFinalFields,
  type BatchTerminalStatus,
} from "./summary.js";

export const BATCH_MANIFEST_FILE = "batch.json";
export const BATCH_TASKS_FILE = "tasks.json";
export const BASELINE_BATCH_KIND = "sandbox_baselines_batch";

export interface ScratchPruneOutcome {
  removedPaths: string[];
}

export interface PreparedBaselineTask {
  bundle: ResolvedTaskBundle;
  modal: ModalSandboxConfig;
  setupCommands: string[];
  setupFingerprint: string;
  rootSnapshotCache?: SandboxRootSnapshotCacheOptions | undefined;
  /**
   * Adapter hook that removes adapter scratch (for example a prepared repo
   * checkout). Baseline runs never prune result/debug: fork planning restores
   * baseline steps from the per-turn trace artifacts.
   */
  pruneScratch?: (() => Promise<ScratchPruneOutcome>) | undefined;
  /** Task-specific verifier grading (see SandboxRunOptions.gradeTest). */
  gradeTest?: ((result: SandboxTestResult) => Promise<boolean>) | undefined;
  /** Bundle manifest path recorded in batch.json for the fork script. */
  bundlePath: string;
}

export interface BaselineBatchTask {
  taskId: string;
  index: number;
  prepare: (context: BaselineBatchTaskContext) => Promise<PreparedBaselineTask>;
}

export interface BaselineBatchTaskContext {
  taskLabel: string;
  resultDir: string;
  appendStatus: (record: Record<string, unknown>) => Promise<void>;
  logger: ProgressLogger;
}

export interface BaselineBatchOptions {
  outDir: string;
  runId: string;
  tasks: BaselineBatchTask[];
  bestModel: ModelRef;
  maxTurns: number;
  sandboxProvider: SandboxProvider;
  /** Base sandbox config; per-task baseImage/workdir come from each bundle's runtime. */
  modal: ModalSandboxConfig;
  modelTimeoutMs: number;
  toolTimeoutMs: number;
  testTimeoutMs: number;
  sandboxOperationTimeoutMs: number;
  setupProgress: SetupProgressConfig;
  taskConcurrency: number;
  uploadExcludes: string[];
  skipExisting: boolean;
  setupOnly: boolean;
  keepDebugArtifacts: boolean;
  logger: ProgressLogger;
  verbose: boolean;
  /** Adapter metadata merged into batch.json (dataset selection, cache config, ...). */
  adapterMetadata?: Record<string, unknown> | undefined;
  batchKind?: string | undefined;
}

export interface BaselineBatchOutcome {
  finalFields: BatchFinalFields;
  failed: number;
  completed: number;
  skipped: number;
}

export async function runBaselineBatch(options: BaselineBatchOptions): Promise<BaselineBatchOutcome> {
  const outDir = options.outDir;
  const statusPath = join(outDir, "status.jsonl");
  const summaryPath = join(outDir, "summary.json");
  const logger = options.logger;
  const startedAt = nowIso();
  const startedAtMs = Date.now();
  const batchArtifactLock = new AsyncMutex();
  const resultsByIndex: Array<BatchTaskResult | undefined> = new Array(options.tasks.length);
  let terminalStatusEventWritten = false;

  const appendStatus = async (record: Record<string, unknown>): Promise<void> => {
    await batchArtifactLock.runExclusive(async () => {
      await mkdir(outDir, { recursive: true });
      await appendJsonl(statusPath, record);
    });
  };
  const recordTaskResult = async (result: BatchTaskResult, event: string): Promise<void> => {
    await batchArtifactLock.runExclusive(async () => {
      resultsByIndex[result.index] = result;
      await appendJsonl(statusPath, { event, taskId: result.taskId, index: result.index });
    });
  };
  const writeTerminalArtifacts = async (
    status: BatchTerminalStatus,
    event: "batch_completed" | "batch_failed" | "batch_aborted",
    eventFields: Record<string, unknown> = {},
    error?: SerializedError | undefined,
  ): Promise<BatchFinalFields> => {
    return await batchArtifactLock.runExclusive(async () => {
      await mkdir(outDir, { recursive: true });
      const { finalFields, results, finishedAt, durationMs } = batchSummaryParts({
        summaryPath,
        statusPath,
        status,
        startedAtMs,
        selectedTaskCount: options.tasks.length,
        unscheduledTaskCount: 0,
        resultsByIndex,
      });
      await appendJsonl(statusPath, { event, ...finalFields, ...eventFields });
      terminalStatusEventWritten = true;
      await writeBatchSummaryFromParts({
        summaryPath,
        startedAt,
        finishedAt,
        durationMs,
        finalFields,
        results,
        error,
      });
      return finalFields;
    });
  };

  try {
    await mkdir(outDir, { recursive: true });
    logger.update({ phase: "starting", lastEvent: "writing batch metadata", completed: 0, failed: 0, skipped: 0, taskTotal: options.tasks.length });
    logger.info("Baseline batch starting", { startedAt, outDir, taskCount: options.tasks.length, bestModel: modelForLog(options.bestModel) });

    const bundlePathsByTaskId = new Map<string, string>();
    const writeBatchManifest = async (): Promise<void> => {
      await batchArtifactLock.runExclusive(async () => {
        await writeJson(join(outDir, BATCH_MANIFEST_FILE), {
          schemaVersion: 1,
          kind: options.batchKind ?? BASELINE_BATCH_KIND,
          runId: options.runId,
          outDir,
          selectedTaskCount: options.tasks.length,
          bestModel: options.bestModel,
          maxTurns: options.maxTurns,
          sandboxProvider: options.sandboxProvider,
          modal: options.modal,
          taskConcurrency: options.taskConcurrency,
          setupOnly: options.setupOnly,
          keepDebugArtifacts: options.keepDebugArtifacts,
          timeouts: {
            modelTimeoutMs: options.modelTimeoutMs,
            toolTimeoutMs: options.toolTimeoutMs,
            testTimeoutMs: options.testTimeoutMs,
            sandboxOperationTimeoutMs: options.sandboxOperationTimeoutMs,
          },
          artifactLayout: {
            runId: options.runId,
            localRunRoot: ".",
            localResultPathTemplate: "tasks/<task-id>/result",
            contextPathTemplate: "tasks/<task-id>/result/contexts/<path-id>/turn-<nnn>.json.gz",
            turnsPathTemplate: "tasks/<task-id>/result/turns.jsonl",
            decisionsPathTemplate: "tasks/<task-id>/result/decisions.jsonl",
            contextReferenceFields: ["contextPath", "contextArtifactPath"],
          },
          ...(options.adapterMetadata === undefined ? {} : { adapter: options.adapterMetadata }),
          tasks: options.tasks.map((task) => ({
            index: task.index,
            taskId: task.taskId,
            bundlePath: bundlePathsByTaskId.get(task.taskId),
          })),
        });
      });
    };
    await writeBatchManifest();

    const runOneTask = async (task: BaselineBatchTask): Promise<BatchTaskResult> => {
      const result = await runBaselineBatchTask({
        task,
        options,
        appendStatus,
        recordTaskResult,
        resultsByIndex,
        onBundlePrepared: async (bundlePath) => {
          bundlePathsByTaskId.set(task.taskId, bundlePath);
          await writeBatchManifest();
        },
      });
      return result;
    };

    await mapWithConcurrency(options.tasks, options.taskConcurrency, runOneTask);

    const counts = resultCounts(knownTaskResults(resultsByIndex));
    logger.update({ ...counts, phase: "finished", lastEvent: "collection finished" });
    const batchStatus: BatchTerminalStatus = counts.failed > 0 ? "failed" : "completed";
    const finalFields = await writeTerminalArtifacts(batchStatus, batchStatus === "completed" ? "batch_completed" : "batch_failed");
    if (counts.failed > 0) {
      logger.warn("Baseline batch finished with task failures", { ...finalFields });
    } else {
      logger.success("Baseline batch finished", { ...finalFields });
    }
    return { finalFields, ...counts };
  } catch (error) {
    const cause = formatErrorForLog(error, { verbose: false });
    if (terminalStatusEventWritten) throw error;
    const serializedError = serializeErrorForArtifact(error);
    let finalFields: BatchFinalFields | undefined;
    try {
      finalFields = await writeTerminalArtifacts("aborted", "batch_aborted", { cause }, serializedError);
    } catch (summaryError) {
      logger.warn("Failed to write aborted batch summary", { cause: formatErrorForLog(summaryError, { verbose: false }), summaryPath });
    }
    logger.update({ phase: "failed", lastEvent: "collection aborted", latestError: cause });
    logger.error("Baseline batch aborted", { cause, artifactPath: finalFields?.summaryPath ?? outDir });
    throw error;
  }
}

async function runBaselineBatchTask(context: {
  task: BaselineBatchTask;
  options: BaselineBatchOptions;
  appendStatus: (record: Record<string, unknown>) => Promise<void>;
  recordTaskResult: (result: BatchTaskResult, event: string) => Promise<void>;
  resultsByIndex: Array<BatchTaskResult | undefined>;
  onBundlePrepared: (bundlePath: string) => Promise<void>;
}): Promise<BatchTaskResult> {
  const { task, options } = context;
  const taskRoot = join(options.outDir, "tasks", task.taskId);
  const resultDir = join(taskRoot, "result");
  const taskStatusPath = join(resultDir, TASK_STATUS_FILE);
  const taskLabel = `${task.index + 1}/${options.tasks.length}`;
  const logger = options.logger;

  logger.update({
    taskIndex: task.index,
    taskTotal: options.tasks.length,
    currentTask: task.taskId,
    phase: "preparing task",
    lastEvent: `preparing task ${task.taskId}`,
    latestError: undefined,
  });

  try {
    const prepared = await task.prepare({
      taskLabel,
      resultDir,
      appendStatus: context.appendStatus,
      logger,
    });
    await context.onBundlePrepared(prepared.bundlePath);
    const bundle = prepared.bundle;
    // A changed verifier invalidates recorded outcomes: skip matching and the
    // completion marker both carry the bundle verifier hash.
    const verifierHash = hashJson({ command: bundle.testCommand, files: bundle.testFiles });

    const existingCompleted = options.skipExisting
      ? await loadExistingCompletedTask({
          taskId: task.taskId,
          index: task.index,
          resultDir,
          setupOnly: options.setupOnly,
          setupFingerprint: prepared.setupFingerprint,
          verifierHash,
          mode: "baseline",
        })
      : undefined;
    if (existingCompleted !== undefined) {
      if (!options.setupOnly && !options.keepDebugArtifacts && prepared.pruneScratch !== undefined) {
        const pruned = await prepared.pruneScratch();
        if (pruned.removedPaths.length > 0) {
          await context.appendStatus({ event: "task_scratch_pruned", taskId: task.taskId, index: task.index, removedPathCount: pruned.removedPaths.length });
        }
      }
      await context.recordTaskResult(existingCompleted, "task_skipped");
      logger.update({ ...resultCounts(knownTaskResults(context.resultsByIndex)), phase: "skipped", lastEvent: `skipped ${task.taskId}` });
      logger.warn("Skipping task with existing completion marker", { task: taskLabel, taskId: task.taskId, artifactPath: taskStatusPath });
      return existingCompleted;
    }

    await context.appendStatus({ event: "task_started", taskId: task.taskId, index: task.index });

    if (!options.setupOnly) await removeTaskCompletionMarkers(resultDir);
    const resumeFromExisting = shouldResumeExistingTrajectoryArtifacts({ resultDir, setupOnly: options.setupOnly, skipExisting: options.skipExisting });

    logger.phase("creating base snapshot", `creating base snapshot for ${task.taskId}`, { task: taskLabel, taskId: task.taskId, resultDir });
    if (options.setupOnly) {
      const existingMode = await readCompletedTaskMode(resultDir);
      const preserveArtifacts = await hasTreeResultArtifacts(resultDir);
      if (!shouldWriteSetupOnlyCompletionMarker(existingMode)) {
        const skipped: BatchTaskResult = { taskId: task.taskId, index: task.index, status: "skipped" };
        await context.recordTaskResult(skipped, "task_setup_only_skipped_existing_baseline");
        logger.update({ ...resultCounts(knownTaskResults(context.resultsByIndex)), phase: "skipped", lastEvent: `setup already validated ${task.taskId}` });
        return skipped;
      }
      const setupOnlyResult = await runSetupOnlyValidation({
        workingDir: bundle.repoDir,
        task: bundle.task,
        sandboxProvider: options.sandboxProvider,
        modal: prepared.modal,
        outDir: resultDir,
        setupCommands: prepared.setupCommands,
        uploadExcludes: options.uploadExcludes,
        setupProgress: options.setupProgress,
        operationTimeoutMs: options.sandboxOperationTimeoutMs,
        preservePrimaryArtifacts: preserveArtifacts,
        onProgress: createSetupOnlyProgressHandler(
          logger,
          {
            taskId: task.taskId,
            taskLabel,
            index: task.index,
            taskConcurrency: options.taskConcurrency,
            artifactDir: resultDir,
            sandboxProvider: options.sandboxProvider,
          },
          context.appendStatus,
        ),
      });
      const completed: BatchTaskResult = { taskId: task.taskId, index: task.index, status: "completed" };
      await writeCompletedTaskResult(resultDir, { mode: "setup_only", setupFingerprint: prepared.setupFingerprint });
      await context.recordTaskResult(completed, "task_setup_only_completed");
      logger.update({ ...resultCounts(knownTaskResults(context.resultsByIndex)), phase: "completed", lastEvent: `setup validated ${task.taskId}` });
      logger.success("Task setup validated", {
        task: taskLabel,
        taskId: task.taskId,
        artifactPath: setupOnlyResult.artifactPath,
        rootSnapshotId: setupOnlyResult.rootSnapshotId,
      });
      return completed;
    }

    const result: SandboxBaselineResult = await collectProviderBaseline(options.sandboxProvider, {
      modal: {
        task: bundle.task,
        message: bundle.prompt,
        workingDir: bundle.repoDir,
        outDir: resultDir,
        modal: prepared.modal,
        bestModel: options.bestModel,
        setupCommands: prepared.setupCommands,
        uploadExcludes: options.uploadExcludes,
        testCommand: bundle.testCommand,
        testFiles: bundle.testFiles,
        maxTurns: options.maxTurns,
        modelTimeoutMs: options.modelTimeoutMs,
        toolTimeoutMs: options.toolTimeoutMs,
        testTimeoutMs: options.testTimeoutMs,
        modalOperationTimeoutMs: options.sandboxOperationTimeoutMs,
        setupHeartbeatIntervalMs: options.setupProgress.heartbeatIntervalMs,
        setupStaleWarningMs: options.setupProgress.staleWarningMs,
        runId: options.runId,
        rootSnapshotCache: prepared.rootSnapshotCache,
        resumeFromExisting,
        gradeTest: prepared.gradeTest,
        onProgress: createRunProgressHandler(
          logger,
          {
            taskId: task.taskId,
            taskLabel,
            index: task.index,
            taskConcurrency: options.taskConcurrency,
            artifactDir: resultDir,
            sandboxProvider: options.sandboxProvider,
          },
          context.appendStatus,
        ),
      },
    });

    const unresolvedFailures = await readUnresolvedTrajectoryFailures(result.trajectoriesPath);
    if (unresolvedFailures.count > 0) {
      throw new Error(
        `Task produced ${unresolvedFailures.count} unresolved path failure(s): ${formatUnresolvedTrajectoryFailures(unresolvedFailures)}. Leaving task incomplete; reruns will repair or resume at path level.`,
      );
    }
    // A baseline task is only complete with an authoritative verifier outcome;
    // model_error/turn_error/max_turns baselines stay failed so the run can
    // never be presented as clean while hiding a dead baseline.
    if (result.status !== "completed" || typeof result.testsPassed !== "boolean") {
      throw new Error(
        `Baseline ended with status ${result.status}${typeof result.testsPassed === "boolean" ? "" : " and no verifier outcome"}; task remains incomplete`,
      );
    }

    if (!options.keepDebugArtifacts && prepared.pruneScratch !== undefined) {
      const pruned = await prepared.pruneScratch();
      await context.appendStatus({ event: "task_scratch_pruned", taskId: task.taskId, index: task.index, removedPathCount: pruned.removedPaths.length });
    }

    logger.phase("writing result", `writing result for ${task.taskId}`, { task: taskLabel, taskId: task.taskId, artifactPath: resultDir });
    const completed: BatchTaskResult = { taskId: task.taskId, index: task.index, status: "completed" };
    await writeCompletedTaskResult(resultDir, { mode: "baseline", setupFingerprint: prepared.setupFingerprint, verifierHash });
    await context.recordTaskResult(completed, "task_completed");
    logger.update({ ...resultCounts(knownTaskResults(context.resultsByIndex)), phase: "completed", lastEvent: `completed ${task.taskId}` });
    logger.success("Task baseline completed", {
      task: taskLabel,
      taskId: task.taskId,
      artifactPath: resultDir,
      status: result.status,
      testsPassed: result.testsPassed,
      turns: result.turnCount,
      modelCalls: result.modelCallCount,
      snapshotCache: result.rootSnapshotCache.status,
    });
    return completed;
  } catch (error) {
    const serializedError = serializeErrorForArtifact(error);
    const errorArtifactPath = await writeTaskErrorArtifact(resultDir, serializedError, logger, options.verbose);
    const failed: BatchTaskResult = { taskId: task.taskId, index: task.index, status: "failed" };
    await context.recordTaskResult(failed, "task_failed");
    const cause = formatErrorForLog(error, { verbose: false });
    logger.update({ ...resultCounts(knownTaskResults(context.resultsByIndex)), phase: "failed", lastEvent: `failed ${task.taskId}`, latestError: cause });
    logger.error("Task failed", { task: taskLabel, taskId: task.taskId, cause, artifactPath: errorArtifactPath ?? resultDir });
    if (options.verbose) logger.error(formatErrorForLog(error, { verbose: true, maxLength: 4_000 }), { artifactPath: errorArtifactPath ?? resultDir });
    return failed;
  }
}
