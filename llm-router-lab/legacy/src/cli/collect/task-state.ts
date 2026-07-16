import { existsSync } from "node:fs";
import { mkdir, readFile, rm, stat } from "node:fs/promises";
import { dirname, join } from "node:path";
import { gunzipSync } from "node:zlib";
import {
  RESULT_DEBUG_DIR,
  RESULT_DEBUG_PATHS_DIR,
  RESULT_CONTEXTS_DIR,
  RESULT_MANIFEST_FILE,
  RESULT_PATHS_FILE,
  RESULT_TURNS_FILE,
} from "../../agent/treeArtifacts.js";
import { writeJson } from "../../storage/jsonl.js";
import type { SerializedError } from "../../types.js";
import { formatErrorForLog, ProgressLogger } from "../../utils/progressLogger.js";

export const TASK_STATUS_FILE = "status.json";
export const TASK_FAILURE_FILE = "failure.json";

const UNRESOLVED_INFRASTRUCTURE_TRAJECTORY_STATUSES = new Set(["turn_error", "test_error"]);
const REPAIRABLE_MODEL_ERROR_STATUS = "retryable_model_provider_error_exhausted";

export type CompletedTaskMode = "baseline" | "setup_only";
type ExistingCompletedTaskMode = CompletedTaskMode;

export interface BatchTaskResult {
  taskId: string;
  index: number;
  status: "completed" | "failed" | "skipped";
}

export async function loadExistingCompletedTask(options: {
  taskId: string;
  index: number;
  resultDir: string;
  setupOnly: boolean;
  setupFingerprint: string;
  verifierHash?: string | undefined;
  mode?: CompletedTaskMode | undefined;
}): Promise<BatchTaskResult | undefined> {
  const expectedMode: CompletedTaskMode = options.setupOnly ? "setup_only" : (options.mode ?? "baseline");
  const status = await readStatusFile(options.resultDir);
  const completionMatches =
    status !== undefined &&
    status.status === "completed" &&
    isCompletedTaskMode(status.mode) &&
    completionModeMatches(status.mode, expectedMode) &&
    status.setupFingerprint === options.setupFingerprint &&
    verifierMatches(status.verifierHash, options.verifierHash, expectedMode);

  if (!completionMatches) return undefined;
  if (isTreeCompletionMode(expectedMode)) {
    if (!(await rawTraceArtifactsExist(options.resultDir))) return undefined;
    const unresolvedFailures = await readUnresolvedTrajectoryFailuresForAnyCompatibleFile(options.resultDir);
    if (unresolvedFailures.count > 0) return undefined;
  }

  return {
    taskId: options.taskId,
    index: options.index,
    status: "skipped",
  };
}

export async function writeCompletedTaskResult(
  resultDir: string,
  options: { mode: CompletedTaskMode; setupFingerprint: string; verifierHash?: string | undefined },
): Promise<void> {
  await mkdir(resultDir, { recursive: true });
  const existing = await readStatusFile(resultDir);
  await writeJson(join(resultDir, TASK_STATUS_FILE), {
    schemaVersion: 1,
    kind: "task_status",
    status: "completed",
    mode: options.mode,
    setupFingerprint: options.setupFingerprint,
    ...(options.verifierHash === undefined ? {} : { verifierHash: options.verifierHash }),
    ...(existing?.training === undefined ? {} : { training: existing.training }),
  });
}

export async function readCompletedTaskMode(resultDir: string): Promise<ExistingCompletedTaskMode | "unknown" | undefined> {
  const parsed = await readStatusFile(resultDir);
  if (parsed === undefined) return undefined;
  if (isCompletedTaskMode(parsed.mode)) return parsed.mode;
  // A completion marker with an unrecognized mode must block overwrites
  // rather than being treated as absent.
  return parsed.status === "completed" ? "unknown" : undefined;
}

export function shouldWriteSetupOnlyCompletionMarker(existingMode: ExistingCompletedTaskMode | "unknown" | undefined): boolean {
  return existingMode === undefined || existingMode === "setup_only";
}

export async function hasTreeResultArtifacts(resultDir: string): Promise<boolean> {
  if (existsSync(join(resultDir, RESULT_PATHS_FILE))) return true;
  const manifest = await readJsonFile(join(resultDir, RESULT_MANIFEST_FILE));
  return isRecord(manifest) && manifest.kind === "run_manifest";
}

export async function removeTaskCompletionMarkers(resultDir: string): Promise<void> {
  await rm(join(resultDir, TASK_STATUS_FILE), { force: true });
  // A fresh attempt owns the failure artifact: a stale failure.json from an
  // earlier failed pass must not outlive the attempt that repaired the task.
  await rm(join(resultDir, TASK_FAILURE_FILE), { force: true });
}

export function shouldResumeExistingTrajectoryArtifacts(options: { resultDir: string; setupOnly: boolean; skipExisting: boolean }): boolean {
  if (options.setupOnly || !options.skipExisting) return false;
  return hasResumableTrajectoryArtifacts(options.resultDir);
}

export interface UnresolvedTrajectoryFailures {
  count: number;
  statuses: Record<string, number>;
}

export async function readUnresolvedTrajectoryFailures(path: string): Promise<UnresolvedTrajectoryFailures> {
  if (!existsSync(path)) return { count: 0, statuses: {} };
  const resultDir = dirname(path);
  const turnModelStatuses = await readLatestTurnModelStatuses(join(resultDir, RESULT_TURNS_FILE));
  const statuses: Record<string, number> = {};
  let count = 0;
  for (const line of (await readFile(path, "utf8")).split(/\r?\n/)) {
    if (line.trim().length === 0) continue;
    let parsed: unknown;
    try {
      parsed = JSON.parse(line) as unknown;
    } catch {
      continue;
    }
    if (!isRecord(parsed) || typeof parsed.status !== "string") continue;
    const unresolved =
      UNRESOLVED_INFRASTRUCTURE_TRAJECTORY_STATUSES.has(parsed.status) ||
      (parsed.status === "model_error" && (await hasRepairableModelProviderFailure(resultDir, parsed, turnModelStatuses)));
    if (!unresolved) continue;
    statuses[parsed.status] = (statuses[parsed.status] ?? 0) + 1;
    count += 1;
  }
  return { count, statuses };
}

export function formatUnresolvedTrajectoryFailures(failures: UnresolvedTrajectoryFailures): string {
  return Object.entries(failures.statuses)
    .sort(([left], [right]) => left.localeCompare(right))
    .map(([status, count]) => `${status}=${count}`)
    .join(", ");
}

export async function writeTaskErrorArtifact(
  resultDir: string,
  error: SerializedError,
  logger: ProgressLogger,
  verbose: boolean,
): Promise<string | undefined> {
  const errorPath = join(resultDir, TASK_FAILURE_FILE);
  try {
    await mkdir(resultDir, { recursive: true });
    await writeJson(errorPath, error);
    return errorPath;
  } catch (artifactError) {
    logger.warn("Failed to write task error artifact", {
      artifactPath: errorPath,
      cause: formatErrorForLog(artifactError, { verbose: false }),
      verbose,
    });
    return undefined;
  }
}

async function readStatusFile(resultDir: string): Promise<Record<string, unknown> | undefined> {
  const parsed = await readJsonFile(join(resultDir, TASK_STATUS_FILE));
  return isRecord(parsed) ? parsed : undefined;
}

async function readJsonFile(path: string): Promise<unknown | undefined> {
  if (!existsSync(path)) return undefined;
  try {
    return JSON.parse(await readFile(path, "utf8")) as unknown;
  } catch {
    return undefined;
  }
}

function isCompletedTaskMode(value: unknown): value is ExistingCompletedTaskMode {
  return value === "baseline" || value === "setup_only";
}

function completionModeMatches(existingMode: ExistingCompletedTaskMode, expectedMode: CompletedTaskMode): boolean {
  return existingMode === expectedMode || (expectedMode === "setup_only" && existingMode === "baseline");
}

function verifierMatches(existingHash: unknown, expectedHash: string | undefined, expectedMode: CompletedTaskMode): boolean {
  if (!isTreeCompletionMode(expectedMode) || expectedHash === undefined) return true;
  return existingHash === expectedHash;
}

function isTreeCompletionMode(mode: ExistingCompletedTaskMode | undefined): mode is "baseline" {
  return mode === "baseline";
}

async function readUnresolvedTrajectoryFailuresForAnyCompatibleFile(resultDir: string): Promise<UnresolvedTrajectoryFailures> {
  return await readUnresolvedTrajectoryFailures(join(resultDir, RESULT_PATHS_FILE));
}

async function readLatestTurnModelStatuses(path: string): Promise<Map<string, string>> {
  const statuses = new Map<string, string>();
  if (!existsSync(path)) return statuses;
  for (const line of (await readFile(path, "utf8")).split(/\r?\n/)) {
    if (line.trim().length === 0) continue;
    let parsed: unknown;
    try {
      parsed = JSON.parse(line) as unknown;
    } catch {
      continue;
    }
    if (!isRecord(parsed) || typeof parsed.pathId !== "string") continue;
    const modelCall = parsed.modelCall;
    if (!isRecord(modelCall) || typeof modelCall.status !== "string") continue;
    statuses.set(parsed.pathId, modelCall.status);
  }
  return statuses;
}

async function hasRepairableModelProviderFailure(
  resultDir: string,
  pathRecord: Record<string, unknown>,
  turnModelStatuses: Map<string, string>,
): Promise<boolean> {
  if (typeof pathRecord.pathId !== "string") return false;
  if (turnModelStatuses.get(pathRecord.pathId) === REPAIRABLE_MODEL_ERROR_STATUS) return true;
  const turns = typeof pathRecord.turns === "number" ? pathRecord.turns : 0;
  for (const turnNumber of modelRetryTurnNumbers(turns)) {
    const outcome = await readFinalModelRetryOutcome(
      join(resultDir, RESULT_DEBUG_DIR, RESULT_DEBUG_PATHS_DIR, pathRecord.pathId, `turn-${String(turnNumber).padStart(3, "0")}`, "model_retries.json"),
    );
    if (outcome === REPAIRABLE_MODEL_ERROR_STATUS) return true;
  }
  return false;
}

function modelRetryTurnNumbers(turns: number): number[] {
  const noTurnFailure = Math.max(1, turns + 1);
  const turnRowFailure = Math.max(1, turns);
  return noTurnFailure === turnRowFailure ? [noTurnFailure] : [noTurnFailure, turnRowFailure];
}

async function readFinalModelRetryOutcome(path: string): Promise<string | undefined> {
  if (!existsSync(path)) return undefined;
  try {
    const parsed = JSON.parse(await readFile(path, "utf8")) as unknown;
    if (!Array.isArray(parsed)) return undefined;
    for (let index = parsed.length - 1; index >= 0; index -= 1) {
      const event = parsed[index];
      if (isRecord(event) && event.kind === "sandbox_model_call_retry" && event.retrying === false && typeof event.outcome === "string") {
        return event.outcome;
      }
    }
    return undefined;
  } catch {
    return undefined;
  }
}

async function rawTraceArtifactsExist(resultDir: string): Promise<boolean> {
  if (![RESULT_MANIFEST_FILE, RESULT_PATHS_FILE, RESULT_TURNS_FILE, RESULT_CONTEXTS_DIR].every((file) => existsSync(join(resultDir, file)))) return false;

  const turnRows = await readTurnContextRows(join(resultDir, RESULT_TURNS_FILE));
  if (turnRows === undefined || turnRows.length === 0) return false;
  for (const row of turnRows) {
    if (typeof row.contextPath !== "string" || !isSafeContextPath(row.contextPath)) return false;
    if (!(await rawContextArtifactMatchesTurn(join(resultDir, row.contextPath), row))) return false;
  }
  return true;
}

async function readTurnContextRows(path: string): Promise<Array<Record<string, unknown>> | undefined> {
  try {
    const rows: Array<Record<string, unknown>> = [];
    for (const line of (await readFile(path, "utf8")).split(/\r?\n/)) {
      if (line.trim().length === 0) continue;
      const parsed = JSON.parse(line) as unknown;
      if (!isRecord(parsed)) return undefined;
      rows.push(parsed);
    }
    return rows;
  } catch {
    return undefined;
  }
}

function isSafeContextPath(contextPath: string): boolean {
  if (!contextPath.startsWith(`${RESULT_CONTEXTS_DIR}/`)) return false;
  return !contextPath.split(/[\\/]/).some((part) => part.length === 0 || part === "." || part === "..");
}

async function rawContextArtifactMatchesTurn(path: string, turn: Record<string, unknown>): Promise<boolean> {
  try {
    const info = await stat(path);
    if (!info.isFile() || info.size === 0) return false;
    const parsed = JSON.parse(gunzipSync(await readFile(path)).toString("utf8")) as unknown;
    if (!isRecord(parsed) || parsed.kind !== "sandbox_turn_raw_context") return false;
    if (typeof turn.pathId === "string" && parsed.pathId !== turn.pathId) return false;
    if (typeof turn.turn === "number" && parsed.turn !== turn.turn) return false;
    return true;
  } catch {
    return false;
  }
}

function hasResumableTrajectoryArtifacts(resultDir: string): boolean {
  const hasPrimaryLedger = existsSync(join(resultDir, RESULT_PATHS_FILE)) || existsSync(join(resultDir, RESULT_TURNS_FILE));
  const hasRootSnapshot = existsSync(join(resultDir, RESULT_DEBUG_DIR, "base-snapshot.json"));
  // Trajectory steps can be rebuilt from either debug traces or the canonical
  // context artifacts, so pruned debug must not flip a task to "start fresh"
  // (which would reset ledgers that resume could have preserved).
  const hasStepEvidence =
    existsSync(join(resultDir, RESULT_DEBUG_DIR, RESULT_DEBUG_PATHS_DIR)) || existsSync(join(resultDir, RESULT_CONTEXTS_DIR));
  return (hasPrimaryLedger || hasRootSnapshot) && hasStepEvidence;
}

export function resultCounts(results: BatchTaskResult[]): { completed: number; failed: number; skipped: number } {
  return {
    completed: results.filter((result) => result.status === "completed").length,
    failed: results.filter((result) => result.status === "failed").length,
    skipped: results.filter((result) => result.status === "skipped").length,
  };
}

export function knownTaskResults(resultsByIndex: Array<BatchTaskResult | undefined>): BatchTaskResult[] {
  return resultsByIndex.filter((result): result is BatchTaskResult => result !== undefined);
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}
