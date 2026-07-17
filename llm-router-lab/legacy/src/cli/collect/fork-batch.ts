import { existsSync } from "node:fs";
import { mkdir, readFile } from "node:fs/promises";
import { isAbsolute, join, resolve } from "node:path";
import type { ModalSandboxConfig } from "../../modal/types.js";
import { DEFAULT_FORK_TASK_SANDBOX_CONCURRENCY } from "../../agent/defaults.js";
import type { SandboxForkResult, SandboxTestResult } from "../../agent/types.js";
import type { ModelRef, SerializedError } from "../../types.js";
import { loadTaskBundle, type ResolvedTaskBundle } from "../../tasks/bundle.js";
import { appendJsonl, writeJson } from "../../storage/jsonl.js";
import { nowIso } from "../../utils/time.js";
import { formatErrorForLog, type ProgressLogger } from "../../utils/progressLogger.js";
import { AsyncMutex, AsyncSemaphore, mapWithConcurrencySettled } from "../../utils/concurrency.js";
import { collectProviderForks } from "../sandbox-flags.js";
import { modelForLog, createRunProgressHandler } from "./progress.js";
import type { SandboxProvider, SetupProgressConfig } from "./types.js";
import { readCompletedTaskMode, resultCounts, knownTaskResults, type BatchTaskResult } from "./task-state.js";
import { serializeErrorForArtifact } from "./errors.js";
import { BASELINE_BATCH_KIND, BATCH_MANIFEST_FILE, type ScratchPruneOutcome } from "./baseline-batch.js";

export const FORKS_MANIFEST_FILE = "forks.json";
export const FORKS_STATUS_FILE = "forks-status.jsonl";
export const FORKS_SUMMARY_FILE = "forks-summary.json";

export interface BaselineBatchManifest {
  kind: string;
  runId: string;
  bestModel: ModelRef;
  maxTurns: number;
  sandboxProvider: SandboxProvider;
  modal: ModalSandboxConfig;
  timeouts: {
    modelTimeoutMs: number;
    toolTimeoutMs: number;
    testTimeoutMs: number;
    sandboxOperationTimeoutMs: number;
  };
  tasks: Array<{ index: number; taskId: string; bundlePath?: string | undefined }>;
}

export interface ForkBatchOptions {
  runDir: string;
  models: ModelRef[];
  taskIds?: string[] | undefined;
  forkSamplePct: number;
  sandboxConcurrency: number;
  rerunCompleted: boolean;
  forkTurnsByTaskId?: Map<string, number[]> | undefined;
  /** Debug pruning is opt-in: traces make completed tasks cheaply re-forkable. */
  pruneDebugArtifacts: boolean;
  pruneScratchForTask?: ((taskId: string) => Promise<ScratchPruneOutcome>) | undefined;
  /** Adapter hook: task-specific verifier grading (see SandboxRunOptions.gradeTest). */
  gradeTestForTask?:
    | ((taskId: string, bundle: ResolvedTaskBundle) => Promise<((result: SandboxTestResult) => Promise<boolean>) | undefined>)
    | undefined;
  sandboxProviderOverride?: SandboxProvider | undefined;
  setupProgress: SetupProgressConfig;
  logger: ProgressLogger;
  verbose: boolean;
}

export interface ForkBatchOutcome {
  completed: number;
  failed: number;
  skipped: number;
  taskCount: number;
  plannedForkCount: number;
  executedForkCount: number;
  reusedForkCount: number;
  decisionCount: number;
  usableDecisionCount: number;
  sandboxConcurrency: number;
  taskSandboxConcurrency: number;
  status: "completed" | "failed";
}

export async function readBaselineBatchManifest(runDir: string): Promise<BaselineBatchManifest> {
  const manifestPath = join(runDir, BATCH_MANIFEST_FILE);
  if (!existsSync(manifestPath)) throw new Error(`--run-dir has no ${BATCH_MANIFEST_FILE}; run the baseline script first`);
  const parsed = JSON.parse(await readFile(manifestPath, "utf8")) as Record<string, unknown>;
  if (typeof parsed.kind !== "string" || !parsed.kind.includes("baselines_batch")) {
    throw new Error(`--run-dir batch manifest kind ${String(parsed.kind)} is not a baseline batch (expected ${BASELINE_BATCH_KIND} or an adapter variant)`);
  }
  const tasks = Array.isArray(parsed.tasks) ? (parsed.tasks as BaselineBatchManifest["tasks"]) : [];
  if (tasks.length === 0) throw new Error("--run-dir batch manifest has no tasks");
  return parsed as unknown as BaselineBatchManifest;
}

async function hasGradedBaselineRow(resultDir: string): Promise<boolean> {
  const pathsPath = join(resultDir, "paths.jsonl");
  if (!existsSync(pathsPath)) return false;
  try {
    for (const line of (await readFile(pathsPath, "utf8")).split(/\r?\n/)) {
      if (line.trim().length === 0) continue;
      const row = JSON.parse(line) as Record<string, unknown>;
      if (row.pathId !== "baseline") continue;
      const test = row.test as Record<string, unknown> | undefined;
      return typeof test?.passed === "boolean";
    }
    return false;
  } catch {
    return false;
  }
}

export async function runForkBatch(options: ForkBatchOptions): Promise<ForkBatchOutcome> {
  const runDir = resolve(options.runDir);
  const logger = options.logger;
  const manifest = await readBaselineBatchManifest(runDir);
  const statusPath = join(runDir, FORKS_STATUS_FILE);
  const summaryPath = join(runDir, FORKS_SUMMARY_FILE);
  const startedAt = nowIso();
  const startedAtMs = Date.now();
  const lock = new AsyncMutex();
  const taskSandboxConcurrency = Math.min(options.sandboxConcurrency, DEFAULT_FORK_TASK_SANDBOX_CONCURRENCY);

  const appendStatus = async (record: Record<string, unknown>): Promise<void> => {
    await lock.runExclusive(async () => {
      await mkdir(runDir, { recursive: true });
      await appendJsonl(statusPath, record);
    });
  };

  const selectedTaskIds = options.taskIds === undefined ? undefined : new Set(options.taskIds);
  const selectedTasks = manifest.tasks.filter((task) => selectedTaskIds === undefined || selectedTaskIds.has(task.taskId));
  if (selectedTaskIds !== undefined) {
    const known = new Set(selectedTasks.map((task) => task.taskId));
    const unknown = [...selectedTaskIds].filter((taskId) => !known.has(taskId));
    if (unknown.length > 0) throw new Error(`Selected task ids are not part of the baseline run: ${unknown.join(", ")}`);
  }
  if (selectedTasks.length === 0) throw new Error("No tasks selected for fork collection");

  const sandboxProvider = options.sandboxProviderOverride ?? manifest.sandboxProvider;
  const bestModel = manifest.bestModel;

  // Global baseline barrier: refuse to plan or run any fork until every
  // selected task has a completed baseline marker AND a baseline path row
  // with an authoritative graded verifier outcome.
  const incomplete: string[] = [];
  for (const task of selectedTasks) {
    const resultDir = join(runDir, "tasks", task.taskId, "result");
    const mode = await readCompletedTaskMode(resultDir);
    if (mode !== "baseline" || !(await hasGradedBaselineRow(resultDir))) incomplete.push(task.taskId);
  }
  if (incomplete.length > 0) {
    throw new Error(
      `Baseline barrier not satisfied: ${incomplete.length}/${selectedTasks.length} selected tasks have no completed baseline (${incomplete.slice(0, 10).join(", ")}${incomplete.length > 10 ? ", ..." : ""}). Finish baselines first.`,
    );
  }

  logger.update({ phase: "starting", lastEvent: "fork batch starting", taskTotal: selectedTasks.length, completed: 0, failed: 0, skipped: 0 });
  logger.info("Fork batch starting", {
    startedAt,
    runDir,
    taskCount: selectedTasks.length,
    models: options.models.map(modelForLog).join(","),
    bestModel: modelForLog(bestModel),
    forkSamplePct: options.forkSamplePct,
    sandboxConcurrency: options.sandboxConcurrency,
    taskSandboxConcurrency,
  });

  await writeJson(join(runDir, FORKS_MANIFEST_FILE), {
    schemaVersion: 1,
    kind: "sandbox_forks_batch",
    runId: manifest.runId,
    runDir,
    baselineBatchKind: manifest.kind,
    bestModel,
    models: options.models,
    modelOrder: "weak_to_strong",
    rolloutPolicy: "suffix_owner",
    forkSamplePct: options.forkSamplePct,
    sandboxConcurrency: options.sandboxConcurrency,
    taskSandboxConcurrency,
    rerunCompleted: options.rerunCompleted,
    selectedTaskCount: selectedTasks.length,
    sandboxProvider,
    createdAt: startedAt,
  });

  // One global gate bounds live suffix rollouts across all tasks; each task gets
  // its own smaller gate so one bad snapshot family cannot monopolize the pool.
  const jobGate = new AsyncSemaphore(options.sandboxConcurrency);
  const resultsByIndex: Array<BatchTaskResult | undefined> = new Array(selectedTasks.length);
  const totals = { plannedForkCount: 0, executedForkCount: 0, reusedForkCount: 0, decisionCount: 0, usableDecisionCount: 0 };

  const runOneTask = async (task: BaselineBatchManifest["tasks"][number], index: number): Promise<BatchTaskResult> => {
    const taskLabel = `${index + 1}/${selectedTasks.length}`;
    const resultDir = join(runDir, "tasks", task.taskId, "result");
    try {
      if (task.bundlePath === undefined) throw new Error(`Baseline batch manifest has no bundlePath for task ${task.taskId}`);
      const bundlePath = isAbsolute(task.bundlePath) ? task.bundlePath : join(runDir, task.bundlePath);
      const bundle = await loadTaskBundle(bundlePath, { requireRepo: false });
      const taskModal: ModalSandboxConfig = { ...manifest.modal, baseImage: bundle.runtime.image, workdir: bundle.runtime.workdir };
      const taskJobGate = new AsyncSemaphore(taskSandboxConcurrency);
      await appendStatus({ event: "task_forks_started", taskId: task.taskId, index });
      logger.update({ taskIndex: index, taskTotal: selectedTasks.length, currentTask: task.taskId, phase: "running forks", lastEvent: `forking ${task.taskId}` });

      const result: SandboxForkResult = await collectProviderForks(sandboxProvider, {
        modal: {
          task: bundle.task,
          message: bundle.prompt,
          workingDir: bundle.repoDir,
          outDir: resultDir,
          modal: taskModal,
          bestModel,
          models: options.models,
          forkSamplePct: options.forkSamplePct,
          sandboxConcurrency: options.sandboxConcurrency,
          forkTurns: options.forkTurnsByTaskId?.get(task.taskId),
          rerunCompleted: options.rerunCompleted,
          runJobExclusive: <T>(job: () => Promise<T>) => taskJobGate.runExclusive(async () => await jobGate.runExclusive(job)),
          uploadExcludes: [],
          testCommand: bundle.testCommand,
          testFiles: bundle.testFiles,
          maxTurns: manifest.maxTurns,
          modelTimeoutMs: manifest.timeouts.modelTimeoutMs,
          toolTimeoutMs: manifest.timeouts.toolTimeoutMs,
          testTimeoutMs: manifest.timeouts.testTimeoutMs,
          modalOperationTimeoutMs: manifest.timeouts.sandboxOperationTimeoutMs,
          setupHeartbeatIntervalMs: options.setupProgress.heartbeatIntervalMs,
          setupStaleWarningMs: options.setupProgress.staleWarningMs,
          runId: manifest.runId,
          gradeTest: await options.gradeTestForTask?.(task.taskId, bundle),
          onProgress: createRunProgressHandler(
            logger,
            {
              taskId: task.taskId,
              taskLabel,
              index,
              taskConcurrency: options.sandboxConcurrency,
              artifactDir: resultDir,
              sandboxProvider,
            },
            appendStatus,
          ),
        },
      });

      totals.plannedForkCount += result.plannedForkCount;
      totals.executedForkCount += result.executedForkCount;
      totals.reusedForkCount += result.reusedForkCount;
      totals.decisionCount += result.decisionCount;
      totals.usableDecisionCount += result.usableDecisionCount;

      if (options.pruneDebugArtifacts && options.pruneScratchForTask !== undefined) {
        const pruned = await options.pruneScratchForTask(task.taskId);
        await appendStatus({ event: "task_scratch_pruned", taskId: task.taskId, index, removedPathCount: pruned.removedPaths.length });
      }

      const completed: BatchTaskResult = { taskId: task.taskId, index, status: "completed" };
      resultsByIndex[index] = completed;
      await appendStatus({
        event: "task_forks_completed",
        taskId: task.taskId,
        index,
        plannedForkCount: result.plannedForkCount,
        executedForkCount: result.executedForkCount,
        reusedForkCount: result.reusedForkCount,
        decisionCount: result.decisionCount,
        usableDecisionCount: result.usableDecisionCount,
      });
      logger.update({ ...resultCounts(knownTaskResults(resultsByIndex)), phase: "completed", lastEvent: `forks completed for ${task.taskId}` });
      logger.success("Task forks completed", {
        task: taskLabel,
        taskId: task.taskId,
        artifactPath: resultDir,
        planned: result.plannedForkCount,
        executed: result.executedForkCount,
        reused: result.reusedForkCount,
        decisions: result.decisionCount,
        usable: result.usableDecisionCount,
      });
      return completed;
    } catch (error) {
      const failed: BatchTaskResult = { taskId: task.taskId, index, status: "failed" };
      resultsByIndex[index] = failed;
      const cause = formatErrorForLog(error, { verbose: false });
      await appendStatus({ event: "task_forks_failed", taskId: task.taskId, index, cause });
      logger.update({ ...resultCounts(knownTaskResults(resultsByIndex)), phase: "failed", lastEvent: `forks failed for ${task.taskId}`, latestError: cause });
      logger.error("Task forks failed", { task: taskLabel, taskId: task.taskId, cause, artifactPath: resultDir });
      if (options.verbose) logger.error(formatErrorForLog(error, { verbose: true, maxLength: 4_000 }), { artifactPath: resultDir });
      return failed;
    }
  };

  let batchError: SerializedError | undefined;
  const taskRun = await mapWithConcurrencySettled(selectedTasks, Math.min(options.sandboxConcurrency, selectedTasks.length), runOneTask);
  if (taskRun.firstError !== undefined) batchError = serializeErrorForArtifact(taskRun.firstError);

  const counts = resultCounts(knownTaskResults(resultsByIndex));
  const status: "completed" | "failed" = counts.failed > 0 || batchError !== undefined ? "failed" : "completed";
  await writeJson(summaryPath, {
    schemaVersion: 1,
    kind: "sandbox_forks_batch_summary",
    startedAt,
    finishedAt: nowIso(),
    durationMs: Date.now() - startedAtMs,
    status,
    taskCount: selectedTasks.length,
    sandboxConcurrency: options.sandboxConcurrency,
    taskSandboxConcurrency,
    ...counts,
    ...totals,
    results: knownTaskResults(resultsByIndex),
    ...(batchError === undefined ? {} : { error: batchError }),
  });
  await appendStatus({
    event: status === "completed" ? "forks_batch_completed" : "forks_batch_failed",
    ...counts,
    ...totals,
    sandboxConcurrency: options.sandboxConcurrency,
    taskSandboxConcurrency,
  });
  if (status === "completed") {
    logger.success("Fork batch finished", { ...counts, ...totals, sandboxConcurrency: options.sandboxConcurrency, taskSandboxConcurrency, summaryPath });
  } else {
    logger.warn("Fork batch finished with failures", { ...counts, ...totals, sandboxConcurrency: options.sandboxConcurrency, taskSandboxConcurrency, summaryPath });
  }

  return { ...counts, taskCount: selectedTasks.length, ...totals, sandboxConcurrency: options.sandboxConcurrency, taskSandboxConcurrency, status };
}
