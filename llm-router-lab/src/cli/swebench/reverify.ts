import { mkdir, readFile, readdir, writeFile } from "node:fs/promises";
import { isMainModule } from "../main-module.js";
import { existsSync } from "node:fs";
import { basename, join, resolve } from "node:path";
import { assertKnownFlags, booleanFlag, numberFlag, parseCli, requiredStringFlag, stringListFlag, stringValueFlag, type Flags } from "../args.js";
import { DEFAULT_DATASET, DEFAULT_CONFIG, DEFAULT_SPLIT, DEFAULT_SWEBENCH_TEST_TIMEOUT_MS } from "../../adapters/swebench/defaults.js";
import type { SandboxHandle } from "../../sandbox/runtime.js";
import { normalizeSandboxThinkingLevel } from "../../agent/thinking.js";
import type { SandboxTrajectoryRecord } from "../../agent/types.js";
import { writeJson, appendJsonl } from "../../storage/jsonl.js";
import type { ModelRef, SerializedError } from "../../types.js";
import { AsyncMutex, mapWithConcurrency, withTimeout } from "../../utils/concurrency.js";
import { hashJson } from "../../utils/hash.js";
import { formatErrorForLog } from "../../utils/progressLogger.js";
import { nowIso } from "../../utils/time.js";
import { ModalSandboxManager } from "../../modal/ModalSandboxManager.js";
import type { ModalSandboxConfig } from "../../modal/types.js";
import { buildDefaultSwebenchTestCommand } from "./prepare-task.js";
import { parseOfficialSwebenchEvalResult, type OfficialSwebenchEvalResult } from "../../adapters/swebench/swebench_harness.js";
import { fetchTaskRowFromHf, readTaskRowFromFile, type SwebenchTaskRow } from "../../adapters/swebench/swebench_rows.js";
import { exportReverifiedTraining, skippedTrainingExport, type TrainingExportResult } from "../../adapters/swebench/reverify_swebench_training.js";

const REVERIFY_FLAGS = [
  "all",
  "config",
  "dataset",
  "dry-run",
  "instance-id",
  "instances-file",
  "modal-app",
  "modal-environment",
  "modal-timeout-ms",
  "out-dir-name",
  "rerun-reverified",
  "retry-attempts",
  "run-dir",
  "sandbox-provider",
  "sandbox-operation-timeout-ms",
  "split",
  "test-timeout-ms",
  "trajectory-concurrency",
] as const;

const DEFAULT_REVERIFY_OUT_DIR_NAME = "reverify-official";
const REVERIFY_LABELER_VERSION = "official_swebench_log_parser_v1";
const DEFAULT_REVERIFY_TEST_TIMEOUT_MS = Math.max(DEFAULT_SWEBENCH_TEST_TIMEOUT_MS, 30 * 60_000);
const DEFAULT_REVERIFY_RETRY_ATTEMPTS = 2;
const DEFAULT_TRAJECTORY_REVERIFY_CONCURRENCY = 1;

export interface ReverifyRecord {
  schemaVersion: 1;
  kind: "swebench_trajectory_reverify";
  createdAt: string;
  instanceId: string;
  trajectoryId: string;
  snapshotId: string;
  status: "passed" | "failed" | "error";
  testsPassed?: boolean | undefined;
  testExitCode?: number | null | undefined;
  durationMs?: number | undefined;
  attemptCount: number;
  testCommandHash: string;
  stdoutPath?: string | undefined;
  stderrPath?: string | undefined;
  testResultPath?: string | undefined;
  errorPath?: string | undefined;
  officialEval?: OfficialSwebenchEvalResult | undefined;
  error?: SerializedError | undefined;
}

interface CliOptions {
  runDir: string;
  instanceIds: string[];
  all: boolean;
  dryRun: boolean;
  outDirName: string;
  rerunReverified: boolean;
  trajectoryConcurrency: number;
  retryAttempts: number;
  testTimeoutMs: number;
  sandboxOperationTimeoutMs: number;
  dataset: string;
  config: string;
  split: string;
  sandboxProvider: ReverifySandboxProvider;
  modalOverrides: Partial<ModalSandboxConfig>;
}

type ReverifySandboxProvider = "modal";

interface ReverifySandboxManager {
  close(): Promise<void>;
  createSandboxFromSnapshot(snapshotId: string): Promise<SandboxHandle>;
  exec(
    sandbox: SandboxHandle,
    command: string,
    options?: { workdir?: string | undefined; timeoutMs?: number | undefined; env?: Record<string, string> | undefined },
  ): Promise<{ stdout: string; stderr: string; exitCode: number }>;
}

interface TaskRunContext {
  instanceId: string;
  taskDir: string;
  resultDir: string;
  reverifyDir: string;
  runJson: Record<string, unknown>;
  bestModel: ModelRef;
  trajectories: SandboxTrajectoryRecord[];
  row: SwebenchTaskRow;
  officialTestCommand: string;
  testCommandHash: string;
  sandboxProvider: ReverifySandboxProvider;
  sandboxConfig: ModalSandboxConfig;
  workdir: string;
}

async function main(): Promise<void> {
  const parsed = parseCli(["reverify-swebench-results", ...process.argv.slice(2)]);
  assertKnownFlags(parsed.flags, REVERIFY_FLAGS, "reverify:swebench-results");
  const options = await optionsFromFlags(parsed.flags);
  const instanceIds = await selectedInstanceIds(options);
  const startedAt = nowIso();
  const taskSummaries = [];

  for (const instanceId of instanceIds) {
    try {
      taskSummaries.push(await reverifyTask(options, instanceId));
    } catch (error) {
      const summary = {
        schemaVersion: 1,
        kind: "swebench_task_reverify_summary",
        createdAt: nowIso(),
        instanceId,
        runDir: options.runDir,
        status: "error",
        error: serializeError(error),
      };
      taskSummaries.push(summary);
      if (!options.dryRun) {
        const reverifyDir = join(options.runDir, "tasks", instanceId, "result", options.outDirName);
        await writeJson(join(reverifyDir, "summary.json"), summary).catch(() => undefined);
      }
    }
  }

  const hasTaskErrors = taskSummaries.some(summaryHasErrors);
  const output = {
    schemaVersion: 1,
    kind: "swebench_reverify_run_summary",
    startedAt,
    finishedAt: nowIso(),
    runDir: options.runDir,
    taskCount: taskSummaries.length,
    status: hasTaskErrors ? "failed" : "completed",
    tasks: taskSummaries,
  };
  if (hasTaskErrors) process.exitCode = 1;
  console.log(JSON.stringify(output, null, 2));
}

async function reverifyTask(options: CliOptions, instanceId: string): Promise<Record<string, unknown>> {
  const context = await loadTaskRunContext(options, instanceId);
  const existing = await readExistingReverifyRecords(context.reverifyDir, context.testCommandHash);
  const testableTrajectories = context.trajectories.filter((trajectory) => isTestableTrajectory(trajectory));
  const pending = options.rerunReverified
    ? testableTrajectories
    : testableTrajectories.filter((trajectory) => !isReusableReverifyRecord(existing.get(trajectory.trajectoryId)));

  if (options.dryRun) return { instanceId, testable: testableTrajectories.length, pending: pending.length, dryRun: true };

  await mkdir(context.reverifyDir, { recursive: true });
  const manager = createReverifySandboxManager(context, options.sandboxOperationTimeoutMs);
  const produced: ReverifyRecord[] = [];
  const artifactWriteLock = new AsyncMutex();
  let reverifyError: SerializedError | undefined;
  const workerErrors: SerializedError[] = [];
  try {
    await mapWithConcurrency(pending, options.trajectoryConcurrency, async (trajectory) => {
      try {
        const record = await reverifyTrajectory({ context, manager, trajectory, options });
        await artifactWriteLock.runExclusive(async () => {
          await appendJsonl(join(context.reverifyDir, "trajectories.jsonl"), record);
          produced.push(record);
        });
      } catch (error) {
        const serialized = serializeError(error);
        await artifactWriteLock.runExclusive(async () => {
          workerErrors.push(serialized);
        });
      }
    });
  } catch (error) {
    reverifyError = serializeError(error);
  } finally {
    await manager.close();
  }

  const latestRecords = new Map(existing);
  if (workerErrors.length === 0 && reverifyError === undefined) {
    for (const trajectory of pending) latestRecords.delete(trajectory.trajectoryId);
  }
  for (const record of produced) latestRecords.set(record.trajectoryId, record);
  const training =
    workerErrors.length === 0 && reverifyError === undefined
      ? await exportReverifiedTraining({ context, records: latestRecords })
      : await skippedTrainingExport(context, "reverify_worker_errors");
  const summary = {
    schemaVersion: 1,
    kind: "swebench_task_reverify_summary",
    createdAt: nowIso(),
    instanceId,
    runDir: options.runDir,
    reverifyDir: context.reverifyDir,
    testCommandHash: context.testCommandHash,
    testCommandFirstLine: context.officialTestCommand.split(/\r?\n/, 1)[0] ?? "",
    testableTrajectoryCount: testableTrajectories.length,
    skippedExistingCount: testableTrajectories.length - pending.length,
    reverifiedCount: produced.length,
    passedCount: [...latestRecords.values()].filter((record) => record.status === "passed").length,
    failedCount: [...latestRecords.values()].filter((record) => record.status === "failed").length,
    errorCount: [...latestRecords.values()].filter((record) => record.status === "error").length,
    workerErrorCount: workerErrors.length,
    ...(workerErrors.length === 0 ? {} : { workerErrors }),
    ...(reverifyError === undefined ? {} : { reverifyError }),
    training,
  };
  await writeJson(join(context.reverifyDir, "summary.json"), summary);
  return summary;
}

function summaryHasErrors(summary: Record<string, unknown>): boolean {
  if (summary.status === "error") return true;
  if (typeof summary.workerErrorCount === "number" && summary.workerErrorCount > 0) return true;
  if (summary.reverifyError !== undefined) return true;
  return false;
}

async function optionsFromFlags(flags: Flags): Promise<CliOptions> {
  const runDir = resolve(requiredStringFlag(flags, "run-dir"));
  const instancesFromFile = await instanceIdsFromFile(flags);
  const instanceIds = uniqueStrings([...stringListFlag(flags, "instance-id"), ...instancesFromFile]);
  const all = booleanFlag(flags, "all");
  if (!all && instanceIds.length === 0) throw new Error("Select tasks with --instance-id/--instances-file, or pass --all");
  const modalApp = stringValueFlag(flags, "modal-app");
  const modalEnvironment = stringValueFlag(flags, "modal-environment");
  const modalTimeoutMs = numberFlag(flags, "modal-timeout-ms");
  const sandboxProvider = parseReverifySandboxProvider(stringValueFlag(flags, "sandbox-provider")) ?? (await sandboxProviderFromBatch(runDir)) ?? "modal";
  const modalOverrides: Partial<ModalSandboxConfig> = {
    ...(modalApp === undefined ? {} : { appName: modalApp }),
    ...(modalEnvironment === undefined ? {} : { environment: modalEnvironment }),
    ...(modalTimeoutMs === undefined ? {} : { timeoutMs: modalTimeoutMs }),
  };
  return {
    runDir,
    instanceIds,
    all,
    dryRun: booleanFlag(flags, "dry-run"),
    outDirName: stringValueFlag(flags, "out-dir-name") ?? DEFAULT_REVERIFY_OUT_DIR_NAME,
    rerunReverified: booleanFlag(flags, "rerun-reverified"),
    trajectoryConcurrency: positiveIntegerFlag(flags, "trajectory-concurrency") ?? DEFAULT_TRAJECTORY_REVERIFY_CONCURRENCY,
    retryAttempts: positiveIntegerFlag(flags, "retry-attempts") ?? DEFAULT_REVERIFY_RETRY_ATTEMPTS,
    testTimeoutMs: positiveIntegerFlag(flags, "test-timeout-ms") ?? DEFAULT_REVERIFY_TEST_TIMEOUT_MS,
    sandboxOperationTimeoutMs: positiveIntegerFlag(flags, "sandbox-operation-timeout-ms") ?? DEFAULT_REVERIFY_TEST_TIMEOUT_MS,
    dataset: stringValueFlag(flags, "dataset") ?? DEFAULT_DATASET,
    config: stringValueFlag(flags, "config") ?? DEFAULT_CONFIG,
    split: stringValueFlag(flags, "split") ?? DEFAULT_SPLIT,
    sandboxProvider,
    modalOverrides,
  };
}

function parseReverifySandboxProvider(value: string | undefined): ReverifySandboxProvider | undefined {
  if (value === undefined) return undefined;
  if (value === "modal") return value;
  throw new Error("--sandbox-provider must be modal");
}

async function sandboxProviderFromBatch(runDir: string): Promise<ReverifySandboxProvider | undefined> {
  const batchPath = join(runDir, "batch.json");
  if (!existsSync(batchPath)) return undefined;
  let batch: unknown;
  try {
    batch = parseJson(await readFile(batchPath, "utf8"), batchPath);
  } catch {
    return undefined;
  }
  return isRecord(batch) ? parseReverifySandboxProvider(typeof batch.sandboxProvider === "string" ? batch.sandboxProvider : undefined) : undefined;
}

async function selectedInstanceIds(options: CliOptions): Promise<string[]> {
  if (!options.all) return options.instanceIds;
  const summaryPath = join(options.runDir, "summary.json");
  if (existsSync(summaryPath)) {
    const summary = parseJson(await readFile(summaryPath, "utf8"), summaryPath);
    if (isRecord(summary) && Array.isArray(summary.results)) {
      const ids = summary.results
        .map((entry) => (isRecord(entry) && typeof entry.instanceId === "string" ? entry.instanceId : undefined))
        .filter((entry): entry is string => entry !== undefined);
      if (ids.length > 0) return uniqueStrings([...ids, ...options.instanceIds]);
    }
  }
  const taskDir = join(options.runDir, "tasks");
  const entries = await readdir(taskDir, { withFileTypes: true });
  return uniqueStrings([
    ...entries.filter((entry) => entry.isDirectory()).map((entry) => entry.name),
    ...options.instanceIds,
  ]).sort();
}

async function loadTaskRunContext(options: CliOptions, instanceId: string): Promise<TaskRunContext> {
  const taskDir = join(options.runDir, "tasks", instanceId);
  const resultDir = join(taskDir, "result");
  const reverifyDir = join(resultDir, options.outDirName);
  const runJsonPath = join(resultDir, "manifest.json");
  const trajectoriesPath = join(resultDir, "paths.jsonl");
  const runJson = parseJson(await readFile(runJsonPath, "utf8"), runJsonPath);
  if (!isRecord(runJson) || runJson.kind !== "run_manifest") throw new Error(`${runJsonPath} must contain a run_manifest object`);
  const bestModel = parseModelRef(runJson.baselineModel, `${runJsonPath}.baselineModel`);
  assertTaskRef(runJson.task, `${runJsonPath}.task`);
  const trajectories = uniqueTrajectoriesById(await readTrajectoryRecords(trajectoriesPath));
  const row = await loadSwebenchRow({ options, instanceId, taskDir });
  const official = await buildDefaultSwebenchTestCommand(row);
  const sandboxConfig = sandboxConfigForTask(options, runJson);
  return {
    instanceId,
    taskDir,
    resultDir,
    reverifyDir,
    runJson,
    bestModel,
    trajectories,
    row,
    officialTestCommand: official.command,
    testCommandHash: hashJson({
      schemaVersion: 1,
      kind: "swebench_official_test_command",
      command: official.command,
      labelerVersion: REVERIFY_LABELER_VERSION,
    }),
    sandboxProvider: options.sandboxProvider,
    sandboxConfig,
    workdir: sandboxConfig.workdir,
  };
}

async function loadSwebenchRow(options: { options: CliOptions; instanceId: string; taskDir: string }): Promise<SwebenchTaskRow> {
  const oracleTaskPath = join(options.taskDir, "prepared", "oracle-task.json");
  if (existsSync(oracleTaskPath)) return await readTaskRowFromFile(oracleTaskPath, options.instanceId);
  return await fetchTaskRowFromHf({
    dataset: options.options.dataset,
    config: options.options.config,
    split: options.options.split,
    instanceId: options.instanceId,
  });
}

function sandboxConfigForTask(options: CliOptions, runJson: Record<string, unknown>): ModalSandboxConfig {
  return modalConfigForTask(options, runJson);
}

function createReverifySandboxManager(context: TaskRunContext, operationTimeoutMs: number): ReverifySandboxManager {
  return new ModalSandboxManager(context.sandboxConfig, { operationTimeoutMs });
}

function modalConfigForTask(options: CliOptions, runJson: Record<string, unknown>): ModalSandboxConfig {
  const sandbox = isRecord(runJson.runtime) ? runJson.runtime : {};
  const baseImage = stringField(sandbox, "baseImage") ?? "python:3.11";
  const appName = options.modalOverrides.appName ?? stringField(sandbox, "appName") ?? "llm-router-lab";
  const workdir = stringField(sandbox, "workdir") ?? "/testbed";
  const environment = options.modalOverrides.environment ?? stringField(sandbox, "environment");
  const timeoutMs = options.modalOverrides.timeoutMs ?? numberField(sandbox, "timeoutMs");
  const idleTimeoutMs = numberField(sandbox, "idleTimeoutMs");
  const snapshotTtlMs = nullableNumberField(sandbox, "snapshotTtlMs");
  return {
    appName,
    baseImage,
    workdir,
    ...(environment === undefined ? {} : { environment }),
    ...(timeoutMs === undefined ? {} : { timeoutMs }),
    ...(idleTimeoutMs === undefined ? {} : { idleTimeoutMs }),
    ...(snapshotTtlMs === undefined ? {} : { snapshotTtlMs }),
  };
}

async function reverifyTrajectory(options: {
  context: TaskRunContext;
  manager: ReverifySandboxManager;
  trajectory: SandboxTrajectoryRecord;
  options: CliOptions;
}): Promise<ReverifyRecord> {
  const { context, manager, trajectory } = options;
  const artifactDir = join(context.reverifyDir, "artifacts", safePathSegment(trajectory.trajectoryId));
  await mkdir(artifactDir, { recursive: true });
  const startedAtMs = Date.now();
  let sandbox: SandboxHandle | undefined;
  let lastError: unknown;
  for (let attempt = 1; attempt <= options.options.retryAttempts; attempt += 1) {
    try {
      sandbox = await manager.createSandboxFromSnapshot(trajectory.finalSnapshotId);
      const result = await manager.exec(sandbox, context.officialTestCommand, {
        workdir: context.workdir,
        timeoutMs: options.options.testTimeoutMs,
      });
      const stdoutPath = join(artifactDir, "stdout.txt");
      const stderrPath = join(artifactDir, "stderr.txt");
      const testResultPath = join(artifactDir, "test_result.json");
      await Promise.all([writeFile(stdoutPath, result.stdout, "utf8"), writeFile(stderrPath, result.stderr, "utf8")]);
      const officialEval = await parseOfficialSwebenchEvalResult({ row: context.row, stdout: result.stdout, stderr: result.stderr });
      const status = officialEval.found ? (officialEval.resolved ? "passed" : "failed") : "error";
      const passed = status === "passed";
      const testResult = {
        schemaVersion: 1,
        kind: "swebench_reverify_test_result",
        instanceId: context.instanceId,
        trajectoryId: trajectory.trajectoryId,
        snapshotId: trajectory.finalSnapshotId,
        exitCode: result.exitCode,
        passed,
        durationMs: Date.now() - startedAtMs,
        testCommandHash: context.testCommandHash,
        officialEval,
      };
      await writeJson(testResultPath, testResult);
      return {
        schemaVersion: 1,
        kind: "swebench_trajectory_reverify",
        createdAt: nowIso(),
        instanceId: context.instanceId,
        trajectoryId: trajectory.trajectoryId,
        snapshotId: trajectory.finalSnapshotId,
        status,
        testsPassed: passed,
        testExitCode: result.exitCode,
        durationMs: Date.now() - startedAtMs,
        attemptCount: attempt,
        testCommandHash: context.testCommandHash,
        stdoutPath,
        stderrPath,
        testResultPath,
        officialEval,
      };
    } catch (error) {
      lastError = error;
      if (attempt < options.options.retryAttempts) await sleep(1_000 * attempt);
    } finally {
      if (sandbox !== undefined) {
        await withTimeout(sandbox.terminate(), 30_000, "Modal sandbox termination timed out").catch(() => undefined);
        sandbox = undefined;
      }
    }
  }

  const serialized = serializeError(lastError);
  const errorPath = join(artifactDir, "error.json");
  await writeJson(errorPath, serialized);
  return {
    schemaVersion: 1,
    kind: "swebench_trajectory_reverify",
    createdAt: nowIso(),
    instanceId: context.instanceId,
    trajectoryId: trajectory.trajectoryId,
    snapshotId: trajectory.finalSnapshotId,
    status: "error",
    durationMs: Date.now() - startedAtMs,
    attemptCount: options.options.retryAttempts,
    testCommandHash: context.testCommandHash,
    errorPath,
    error: serialized,
  };
}

function isTestableTrajectory(trajectory: SandboxTrajectoryRecord): boolean {
  return typeof trajectory.finalSnapshotId === "string" && trajectory.finalSnapshotId.length > 0;
}

function uniqueTrajectoriesById(trajectories: SandboxTrajectoryRecord[]): SandboxTrajectoryRecord[] {
  const latest = new Map<string, SandboxTrajectoryRecord>();
  for (const trajectory of trajectories) {
    latest.delete(trajectory.trajectoryId);
    latest.set(trajectory.trajectoryId, trajectory);
  }
  return [...latest.values()];
}

function isReusableReverifyRecord(record: ReverifyRecord | undefined): boolean {
  return record?.status === "passed" || record?.status === "failed";
}

async function readExistingReverifyRecords(reverifyDir: string, testCommandHash: string): Promise<Map<string, ReverifyRecord>> {
  const records = new Map<string, ReverifyRecord>();
  const path = join(reverifyDir, "trajectories.jsonl");
  if (!existsSync(path)) return records;
  const lines = (await readFile(path, "utf8")).split(/\r?\n/);
  for (const line of lines) {
    if (line.trim().length === 0) continue;
    let parsed: unknown;
    try {
      parsed = JSON.parse(line) as unknown;
    } catch {
      continue;
    }
    const record = parseReverifyRecord(parsed);
    if (record !== undefined && record.testCommandHash === testCommandHash) records.set(record.trajectoryId, record);
  }
  return records;
}

function parseReverifyRecord(value: unknown): ReverifyRecord | undefined {
  if (!isRecord(value)) return undefined;
  if (typeof value.trajectoryId !== "string" || typeof value.testCommandHash !== "string") return undefined;
  return value as unknown as ReverifyRecord;
}

async function readTrajectoryRecords(path: string): Promise<SandboxTrajectoryRecord[]> {
  const records: SandboxTrajectoryRecord[] = [];
  const lines = (await readFile(path, "utf8")).split(/\r?\n/);
  for (const line of lines) {
    if (line.trim().length === 0) continue;
    let parsed: unknown;
    try {
      parsed = JSON.parse(line) as unknown;
    } catch {
      continue;
    }
    const trajectory = parseTrajectoryForReverify(parsed);
    if (trajectory !== undefined) records.push(trajectory);
  }
  return records;
}

export function parseTrajectoryForReverify(value: unknown): SandboxTrajectoryRecord | undefined {
  if (!isRecord(value)) return undefined;
  const trajectoryId = typeof value.pathId === "string" ? value.pathId : typeof value.trajectoryId === "string" ? value.trajectoryId : undefined;
  const finalSnapshotId =
    typeof value.finalSnapshot === "string" && value.finalSnapshot.length > 0
      ? value.finalSnapshot
      : typeof value.finalSnapshotId === "string" && value.finalSnapshotId.length > 0
        ? value.finalSnapshotId
        : undefined;
  if (trajectoryId === undefined || finalSnapshotId === undefined) return undefined;
  return { ...value, trajectoryId, finalSnapshotId } as unknown as SandboxTrajectoryRecord;
}

function assertTaskRef(value: unknown, label: string): void {
  if (!isRecord(value)) throw new Error(`${label} must be an object`);
  if (typeof value.environment !== "string" || typeof value.taskId !== "string") throw new Error(`${label} must contain environment and taskId`);
}

function parseModelRef(value: unknown, label: string): ModelRef {
  if (!isRecord(value)) throw new Error(`${label} must be an object`);
  if (typeof value.provider !== "string" || typeof value.model !== "string") throw new Error(`${label} must contain provider and model`);
  return {
    provider: value.provider,
    model: value.model,
    ...(typeof value.thinkingLevel === "string" ? { thinkingLevel: normalizeSandboxThinkingLevel(value.thinkingLevel) } : {}),
  };
}

async function instanceIdsFromFile(flags: Flags): Promise<string[]> {
  const path = stringValueFlag(flags, "instances-file");
  if (path === undefined) return [];
  const text = await readFile(path, "utf8");
  return text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line.length > 0 && !line.startsWith("#"));
}

function uniqueStrings(values: string[]): string[] {
  return [...new Set(values)].sort();
}

function positiveIntegerFlag(flags: Flags, name: string): number | undefined {
  const value = numberFlag(flags, name);
  if (value === undefined) return undefined;
  if (!Number.isInteger(value) || value <= 0) throw new Error(`--${name} must be a positive integer`);
  return value;
}

function stringField(record: Record<string, unknown>, key: string): string | undefined {
  const value = record[key];
  return typeof value === "string" && value.length > 0 ? value : undefined;
}

function numberField(record: Record<string, unknown>, key: string): number | undefined {
  const value = record[key];
  return typeof value === "number" && Number.isFinite(value) ? value : undefined;
}

function nullableNumberField(record: Record<string, unknown>, key: string): number | null | undefined {
  const value = record[key];
  if (value === null) return null;
  return typeof value === "number" && Number.isFinite(value) ? value : undefined;
}

function safePathSegment(value: string): string {
  return basename(value.replace(/[^a-zA-Z0-9_.-]+/g, "_"));
}

function parseJson(text: string, path: string): unknown {
  try {
    return JSON.parse(text) as unknown;
  } catch (error) {
    throw new Error(`${path} must contain valid JSON: ${error instanceof Error ? error.message : String(error)}`);
  }
}

function serializeError(error: unknown): SerializedError {
  if (error instanceof Error) {
    return {
      message: error.message,
      name: error.name,
      ...(error.stack === undefined ? {} : { stack: error.stack }),
    };
  }
  return { message: formatErrorForLog(error, { verbose: false }), name: "Error" };
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

if (isMainModule(import.meta.url)) {
  main().catch((error) => {
    console.error(error instanceof Error ? error.stack || error.message : String(error));
    process.exit(1);
  });
}
