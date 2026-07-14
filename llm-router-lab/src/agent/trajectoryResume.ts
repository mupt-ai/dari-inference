import { existsSync } from "node:fs";
import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { gunzipSync } from "node:zlib";
import { relativeContextPath } from "./treeArtifacts.js";
import { classifyModelTurnError } from "./modelRetry.js";
import { isSandboxThinkingLevel } from "./thinking.js";
import type {
  PiAgentTurnTrace,
  SandboxModelCallStatus,
  SandboxOneTurnResult,
  SandboxTrajectoryRecord,
  SandboxTurnRecord,
} from "./types.js";
import type { TreeSearchSandboxManager } from "../sandbox/runtime.js";
import type { TreeSearchArtifacts } from "./treeArtifacts.js";
import type { RunTrajectoryResult, SnapshotRef, TrajectoryStep } from "./trajectoryTypes.js";
import type { JsonObject, ModelRef, TaskRef } from "../types.js";

export const TRAJECTORY_RESUME_FILE = "resume-decisions.json";

export type TrajectoryResumeAction =
  | "skip_completed_trajectory"
  | "resume_trajectory"
  | "repair_retryable_model_provider_failure"
  | "repair_sandbox_infrastructure_failure"
  | "retain_non_retryable_model_error"
  | "retain_corrupt_trajectory"
  | "run_missing_trajectory";

export interface TrajectoryResumeDecision {
  schemaVersion: 1;
  kind: "sandbox_trajectory_resume_decision";
  trajectoryId: string;
  action: TrajectoryResumeAction;
  reason: string;
  oldStatus?: string | undefined;
  startSnapshotId?: string | undefined;
  startDepth?: number | undefined;
  oldTurnCount?: number | undefined;
  preservedTurnCount?: number | undefined;
  modelCallStatus?: SandboxModelCallStatus | undefined;
}

export interface ExistingTrajectoryState {
  trajectoryId: string;
  record?: SandboxTrajectoryRecord | undefined;
  steps: TrajectoryStep[];
  corruptReason?: string | undefined;
  modelErrorStatus?: SandboxModelCallStatus | undefined;
  turnErrorHasExhaustedInfraRetries: boolean;
  testErrorHasExhaustedInfraRetries: boolean;
}

export interface SandboxTreeResumeState {
  rootSnapshotId: string;
  runId?: string | undefined;
  existing: Map<string, ExistingTrajectoryState>;
  decisions: TrajectoryResumeDecision[];
}

interface ExistingRunIdentity {
  runId: string;
  task: TaskRef;
  baselineModel?: ModelRef | undefined;
}

export interface TrajectoryResumePlan {
  decision: TrajectoryResumeDecision;
  existing?: ExistingTrajectoryState | undefined;
  reuse?: RunTrajectoryResult | undefined;
  start?: SnapshotRef | undefined;
  prefixSteps?: TrajectoryStep[] | undefined;
}

export async function loadSandboxTreeResumeState(options: {
  artifacts: Pick<TreeSearchArtifacts, "outDir" | "runPath" | "rootPath" | "turnsPath" | "trajectoriesPath" | "artifactsRoot">;
  manager: Pick<TreeSearchSandboxManager, "snapshotExists">;
  expectedResumeKey: string;
}): Promise<SandboxTreeResumeState | undefined> {
  const existingResumeKey = await readExistingResumeKey(options.artifacts.runPath);
  if (existingResumeKey !== options.expectedResumeKey) return undefined;
  const runIdentity = await readExistingRunIdentity(options.artifacts.runPath);

  // The debug record is authoritative when present; after debug pruning the
  // baseline path row's startSnapshot carries the same root snapshot id.
  const rootSnapshotId =
    (await readExistingRootSnapshotId(options.artifacts.rootPath)) ?? (await rootSnapshotIdFromLedger(options.artifacts.trajectoriesPath));
  if (rootSnapshotId === undefined) {
    return hasExistingTrajectoryLedgers(options.artifacts)
      ? corruptResumeState("unknown", "existing path ledgers are present but no root snapshot id is recoverable")
      : undefined;
  }
  if (!(await options.manager.snapshotExists(rootSnapshotId))) {
    return corruptResumeState(rootSnapshotId, `existing root snapshot ${rootSnapshotId} is unavailable`);
  }

  const [turnRows, trajectoryRows] = await Promise.all([
    readJsonlFile(options.artifacts.turnsPath),
    readJsonlFile(options.artifacts.trajectoriesPath),
  ]);
  if (turnRows.status === "corrupt") return corruptResumeState(rootSnapshotId, turnRows.reason);
  if (trajectoryRows.status === "corrupt") return corruptResumeState(rootSnapshotId, trajectoryRows.reason);

  const turnsByTrajectory = new Map<string, SandboxTurnRecord[]>();
  for (const value of turnRows.rows) {
    const turn = parseSandboxTurnRecord(value, options.artifacts.artifactsRoot, runIdentity);
    if (turn === undefined) continue;
    const turns = turnsByTrajectory.get(turn.trajectoryId) ?? [];
    turns.push(turn);
    turnsByTrajectory.set(turn.trajectoryId, turns);
  }

  const recordsByTrajectory = new Map<string, SandboxTrajectoryRecord>();
  for (const value of trajectoryRows.rows) {
    const record = parseSandboxTrajectoryRecord(value, options.artifacts.artifactsRoot, runIdentity);
    if (record !== undefined) recordsByTrajectory.set(record.trajectoryId, record);
  }

  const trajectoryIds = new Set([...turnsByTrajectory.keys(), ...recordsByTrajectory.keys()]);
  const existing = new Map<string, ExistingTrajectoryState>();
  for (const trajectoryId of trajectoryIds) {
    const record = recordsByTrajectory.get(trajectoryId);
    const turns = [...(turnsByTrajectory.get(trajectoryId) ?? [])].sort((left, right) => left.turnIndex - right.turnIndex);
    const { steps, corruptReason } = await loadTrajectorySteps(turns, options.artifacts.outDir);
    const duplicateTurn = firstDuplicateTurnIndex(turns);
    const turnCountMismatch =
      record !== undefined && record.turns !== steps.length && !(isInfrastructureFailureStatus(record.status) && record.turns === steps.length);
    existing.set(trajectoryId, {
      trajectoryId,
      ...(record === undefined ? {} : { record }),
      steps,
      ...(corruptReason ?? duplicateTurn ?? turnCountMismatch
        ? { corruptReason: corruptReason ?? duplicateTurn ?? `trajectory record turn count ${record?.turns ?? "unknown"} does not match ${steps.length} turn ledger rows` }
        : {}),
      ...(record?.status === "model_error"
        ? {
            modelErrorStatus: await readModelRetryStatus(
              join(options.artifacts.artifactsRoot, trajectoryId, `turn-${String(modelRetryTurnNumber(record, steps)).padStart(3, "0")}`, "model_retries.json"),
            ),
          }
        : {}),
      turnErrorHasExhaustedInfraRetries: await hasExhaustedSandboxInfraRetry(
        join(options.artifacts.artifactsRoot, trajectoryId, `turn-${String((record?.turns ?? steps.length) + 1).padStart(3, "0")}`, "infra_retries.json"),
      ),
      testErrorHasExhaustedInfraRetries: await hasExhaustedSandboxInfraRetry(join(options.artifacts.artifactsRoot, trajectoryId, "test", "infra_retries.json")),
    });
  }

  return {
    rootSnapshotId,
    ...(runIdentity?.runId === undefined ? {} : { runId: runIdentity.runId }),
    existing,
    decisions: [],
  };
}

export function planTrajectoryResume(options: {
  resume: SandboxTreeResumeState | undefined;
  trajectoryId: string;
  defaultStart: SnapshotRef;
  maxTurns: number;
}): TrajectoryResumePlan {
  const existing = options.resume?.existing.get(options.trajectoryId);
  if (existing === undefined) {
    return {
      decision: createDecision({
        trajectoryId: options.trajectoryId,
        action: "run_missing_trajectory",
        reason: "no prior trajectory record exists",
        start: options.defaultStart,
      }),
      start: options.defaultStart,
      prefixSteps: [],
    };
  }

  if (existing.corruptReason !== undefined) {
    return retainCorrupt(existing, existing.corruptReason);
  }

  const record = existing.record;
  if (record === undefined) {
    const latest = latestStep(existing.steps);
    if (latest === undefined) {
      return retainCorrupt(existing, "trajectory has turn rows but no trajectory record or valid latest turn");
    }
    const start = { snapshotId: latest.turn.snapshotId, depth: latest.turn.depth };
    return {
      existing,
      decision: createDecision({
        trajectoryId: existing.trajectoryId,
        action: "resume_trajectory",
        reason: "trajectory has valid turns but no terminal trajectory record",
        start,
        oldTurnCount: existing.steps.length,
        preservedTurnCount: existing.steps.length,
      }),
      start,
      prefixSteps: existing.steps,
    };
  }

  if (record.startSnapshotId !== options.defaultStart.snapshotId) {
    return rerunFromPlannedStart(existing, options.defaultStart, "existing trajectory start snapshot does not match the current plan");
  }

  if (isCompletedOrTested(record)) {
    return reuseExisting(existing, "skip_completed_trajectory", "trajectory is already completed or tested");
  }

  if (record.status === "model_error") {
    const failedStep = latestStep(existing.steps);
    if (failedStep === undefined || failedStep.firstStepStatus !== "model_error") {
      if (existing.modelErrorStatus?.status === "retryable_model_provider_error_exhausted") {
        const start = { snapshotId: record.finalSnapshotId, depth: record.turns };
        return {
          existing,
          decision: createDecision({
            trajectoryId: existing.trajectoryId,
            action: "repair_retryable_model_provider_failure",
            reason: "model_error has exhausted retryable provider retries without a turn ledger row",
            oldStatus: record.status,
            start,
            oldTurnCount: existing.steps.length,
            preservedTurnCount: existing.steps.length,
            modelCallStatus: existing.modelErrorStatus,
          }),
          start,
          prefixSteps: existing.steps,
        };
      }
      if (existing.modelErrorStatus?.status === "non_retryable_model_error") {
        return reuseExisting(existing, "retain_non_retryable_model_error", "model_error is not classified as a retryable provider/transport failure");
      }
      return retainCorrupt(existing, "model_error trajectory has no failed turn record or model retry artifact");
    }
    if (isRepairableModelProviderFailure(failedStep)) {
      const start = { snapshotId: failedStep.turn.parentSnapshotId, depth: failedStep.turn.turnIndex };
      const prefixSteps = existing.steps.slice(0, -1);
      return {
        existing,
        decision: createDecision({
          trajectoryId: existing.trajectoryId,
          action: "repair_retryable_model_provider_failure",
          reason: "latest model_error is a retryable provider/transport failure",
          oldStatus: record.status,
          start,
          oldTurnCount: existing.steps.length,
          preservedTurnCount: prefixSteps.length,
          modelCallStatus: failedStep.turn.modelCallStatus,
        }),
        start,
        prefixSteps,
      };
    }
    return reuseExisting(existing, "retain_non_retryable_model_error", "model_error is not classified as a retryable provider/transport failure");
  }

  if (record.status === "turn_error") {
    if (!existing.turnErrorHasExhaustedInfraRetries) {
      return rerunFromPlannedStart(existing, options.defaultStart, "turn_error trajectory has no exhausted sandbox infrastructure retry artifact");
    }
    const start = { snapshotId: record.finalSnapshotId, depth: record.turns };
    return {
      existing,
      decision: createDecision({
        trajectoryId: existing.trajectoryId,
        action: "repair_sandbox_infrastructure_failure",
        reason: "turn_error has exhausted sandbox infrastructure retry artifacts",
        oldStatus: record.status,
        start,
        oldTurnCount: existing.steps.length,
        preservedTurnCount: existing.steps.length,
      }),
      start,
      prefixSteps: existing.steps,
    };
  }

  if (record.status === "test_error") {
    if (!existing.testErrorHasExhaustedInfraRetries) {
      return rerunFromPlannedStart(existing, options.defaultStart, "test_error trajectory has no exhausted sandbox infrastructure retry artifact");
    }
    return {
      existing,
      decision: createDecision({
        trajectoryId: existing.trajectoryId,
        action: "repair_sandbox_infrastructure_failure",
        reason: "test_error has exhausted sandbox infrastructure retry artifacts; rerunning trajectory",
        oldStatus: record.status,
        start: options.defaultStart,
        oldTurnCount: existing.steps.length,
        preservedTurnCount: 0,
      }),
      start: options.defaultStart,
      prefixSteps: [],
    };
  }

  const latest = latestStep(existing.steps);
  if (latest !== undefined && !latest.turn.terminal && latest.turn.depth < options.maxTurns) {
    const start = { snapshotId: latest.turn.snapshotId, depth: latest.turn.depth };
    return {
      existing,
      decision: createDecision({
        trajectoryId: existing.trajectoryId,
        action: "resume_trajectory",
        reason: `trajectory status ${record.status} can resume from latest valid snapshot`,
        oldStatus: record.status,
        start,
        oldTurnCount: existing.steps.length,
        preservedTurnCount: existing.steps.length,
      }),
      start,
      prefixSteps: existing.steps,
    };
  }

  return retainCorrupt(existing, `trajectory status ${record.status} is not safely resumable`);
}

export function combineTrajectoryResumeResult(options: {
  previous: ExistingTrajectoryState | undefined;
  prefixSteps: TrajectoryStep[];
  rerun: RunTrajectoryResult;
}): RunTrajectoryResult {
  if (options.prefixSteps.length === 0 && options.previous === undefined) return options.rerun;
  const previousRecord = options.previous?.record;
  const steps = [...options.prefixSteps, ...options.rerun.steps];
  const preTurnSnapshots = [...preTurnSnapshotsFromSteps(options.prefixSteps), ...options.rerun.preTurnSnapshots];
  const prefixModelCalls = options.prefixSteps.reduce((total, step) => total + modelCallsForTurn(step.turn), 0);
  return {
    record: {
      ...options.rerun.record,
      startSnapshotId: previousRecord?.startSnapshotId ?? options.rerun.record.startSnapshotId,
      turns: steps.length,
      modelCalls: prefixModelCalls + options.rerun.record.modelCalls,
    },
    preTurnSnapshots,
    steps,
    turnCount: steps.length,
  };
}

export function reusableTrajectoryResult(existing: ExistingTrajectoryState): RunTrajectoryResult | undefined {
  if (existing.record === undefined) return undefined;
  return {
    record: existing.record,
    preTurnSnapshots: preTurnSnapshotsFromSteps(existing.steps),
    steps: existing.steps,
    turnCount: existing.steps.length,
  };
}

function corruptResumeState(rootSnapshotId: string, reason: string): SandboxTreeResumeState {
  return {
    rootSnapshotId,
    existing: new Map(),
    decisions: [
      createDecision({
        trajectoryId: "*",
        action: "retain_corrupt_trajectory",
        reason,
      }),
    ],
  };
}

function hasExistingTrajectoryLedgers(artifacts: Pick<TreeSearchArtifacts, "turnsPath" | "trajectoriesPath">): boolean {
  return existsSync(artifacts.turnsPath) || existsSync(artifacts.trajectoriesPath);
}

function reuseExisting(
  existing: ExistingTrajectoryState,
  action: Extract<TrajectoryResumeAction, "skip_completed_trajectory" | "retain_non_retryable_model_error">,
  reason: string,
): TrajectoryResumePlan {
  return {
    existing,
    decision: createDecision({
      trajectoryId: existing.trajectoryId,
      action,
      reason,
      oldStatus: existing.record?.status,
      oldTurnCount: existing.steps.length,
      preservedTurnCount: existing.steps.length,
      modelCallStatus: latestStep(existing.steps)?.turn.modelCallStatus ?? existing.modelErrorStatus,
    }),
    reuse: reusableTrajectoryResult(existing),
  };
}

function rerunFromPlannedStart(existing: ExistingTrajectoryState, start: SnapshotRef, reason: string): TrajectoryResumePlan {
  return {
    existing,
    decision: createDecision({
      trajectoryId: existing.trajectoryId,
      action: "run_missing_trajectory",
      reason,
      oldStatus: existing.record?.status,
      start,
      oldTurnCount: existing.steps.length,
      preservedTurnCount: 0,
    }),
    start,
    prefixSteps: [],
  };
}

function retainCorrupt(existing: ExistingTrajectoryState, reason: string): TrajectoryResumePlan {
  return {
    existing,
    decision: createDecision({
      trajectoryId: existing.trajectoryId,
      action: "retain_corrupt_trajectory",
      reason,
      oldStatus: existing.record?.status,
      oldTurnCount: existing.steps.length,
      preservedTurnCount: existing.steps.length,
    }),
    reuse: reusableTrajectoryResult(existing),
  };
}

function createDecision(options: {
  trajectoryId: string;
  action: TrajectoryResumeAction;
  reason: string;
  oldStatus?: string | undefined;
  start?: SnapshotRef | undefined;
  oldTurnCount?: number | undefined;
  preservedTurnCount?: number | undefined;
  modelCallStatus?: SandboxModelCallStatus | undefined;
}): TrajectoryResumeDecision {
  return {
    schemaVersion: 1,
    kind: "sandbox_trajectory_resume_decision",
    trajectoryId: options.trajectoryId,
    action: options.action,
    reason: options.reason,
    ...(options.oldStatus === undefined ? {} : { oldStatus: options.oldStatus }),
    ...(options.start === undefined ? {} : { startSnapshotId: options.start.snapshotId, startDepth: options.start.depth }),
    ...(options.oldTurnCount === undefined ? {} : { oldTurnCount: options.oldTurnCount }),
    ...(options.preservedTurnCount === undefined ? {} : { preservedTurnCount: options.preservedTurnCount }),
    ...(options.modelCallStatus === undefined ? {} : { modelCallStatus: options.modelCallStatus }),
  };
}

async function readExistingResumeKey(path: string): Promise<string | undefined> {
  if (!existsSync(path)) return undefined;
  try {
    const parsed = JSON.parse(await readFile(path, "utf8")) as unknown;
    if (!isRecord(parsed) || parsed.kind !== "run_manifest" || typeof parsed.resumeKey !== "string") return undefined;
    return parsed.resumeKey;
  } catch {
    return undefined;
  }
}

async function readExistingRunIdentity(path: string): Promise<ExistingRunIdentity | undefined> {
  if (!existsSync(path)) return undefined;
  try {
    const parsed = JSON.parse(await readFile(path, "utf8")) as unknown;
    if (!isRecord(parsed) || parsed.kind !== "run_manifest" || typeof parsed.runId !== "string") return undefined;
    const task = parseTaskRef(parsed.task);
    if (task === undefined) return undefined;
    const baselineModel = parseModelRef(parsed.baselineModel);
    return {
      runId: parsed.runId,
      task,
      ...(baselineModel === undefined ? {} : { baselineModel }),
    };
  } catch {
    return undefined;
  }
}

async function rootSnapshotIdFromLedger(trajectoriesPath: string): Promise<string | undefined> {
  if (!existsSync(trajectoriesPath)) return undefined;
  try {
    for (const line of (await readFile(trajectoriesPath, "utf8")).split(/\r?\n/)) {
      if (line.trim().length === 0) continue;
      const parsed = JSON.parse(line) as unknown;
      if (isRecord(parsed) && parsed.pathId === "baseline" && typeof parsed.startSnapshot === "string" && parsed.startSnapshot.length > 0) {
        return parsed.startSnapshot;
      }
    }
    return undefined;
  } catch {
    return undefined;
  }
}

async function readExistingRootSnapshotId(path: string): Promise<string | undefined> {
  if (!existsSync(path)) return undefined;
  try {
    const parsed = JSON.parse(await readFile(path, "utf8")) as unknown;
    if (!isRecord(parsed) || parsed.kind !== "base_snapshot") return undefined;
    if (typeof parsed.snapshotId === "string") return parsed.snapshotId;
    if (typeof parsed.rootSnapshotId === "string") return parsed.rootSnapshotId;
    return undefined;
  } catch {
    return undefined;
  }
}

async function readJsonlFile(path: string): Promise<{ status: "ok"; rows: unknown[] } | { status: "corrupt"; reason: string }> {
  if (!existsSync(path)) return { status: "ok", rows: [] };
  const rows: unknown[] = [];
  const lines = (await readFile(path, "utf8")).split(/\r?\n/);
  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index]!.trim();
    if (line.length === 0) continue;
    try {
      rows.push(JSON.parse(line) as unknown);
    } catch {
      return { status: "corrupt", reason: `${path} has invalid JSON on line ${index + 1}` };
    }
  }
  return { status: "ok", rows };
}

async function loadTrajectorySteps(
  turns: SandboxTurnRecord[],
  outDir: string,
): Promise<{ steps: TrajectoryStep[]; corruptReason?: string | undefined }> {
  const steps: TrajectoryStep[] = [];
  for (const turn of turns) {
    const trace = await readTurnTrace(turn.tracePath);
    if (trace !== undefined) {
      steps.push({
        input: trace.input,
        assistantMessage: trace.assistantMessage,
        turn,
        firstStepStatus: trace.hadModelError ? "model_error" : "ok",
      });
      continue;
    }
    // Debug traces may have been pruned; the canonical context artifact holds
    // the same prompt/messages payload and keeps pruned tasks resumable.
    const contextStep = await readTurnStepFromContext(turn, outDir);
    if (contextStep === undefined) {
      return { steps, corruptReason: `missing or invalid turn trace and context artifact for ${turn.trajectoryId} turn ${turn.turnIndex + 1}` };
    }
    steps.push(contextStep);
  }
  return { steps };
}

async function readTurnStepFromContext(turn: SandboxTurnRecord, outDir: string): Promise<TrajectoryStep | undefined> {
  const contextPath = join(outDir, relativeContextPath(turn.trajectoryId, turn.turnIndex + 1));
  if (!existsSync(contextPath)) return undefined;
  try {
    const parsed = JSON.parse(gunzipSync(await readFile(contextPath)).toString("utf8")) as unknown;
    if (!isRecord(parsed) || parsed.kind !== "sandbox_turn_raw_context") return undefined;
    if (typeof parsed.systemPrompt !== "string" || !Array.isArray(parsed.messages) || !isRecord(parsed.assistantMessage)) return undefined;
    const modelCallStatus = isRecord(parsed.modelCall) && typeof parsed.modelCall.status === "string" ? parsed.modelCall.status : undefined;
    return {
      input: {
        systemPrompt: parsed.systemPrompt,
        messages: parsed.messages as TrajectoryStep["input"]["messages"],
        availableTools: (Array.isArray(parsed.availableTools) ? parsed.availableTools : []) as TrajectoryStep["input"]["availableTools"],
      },
      assistantMessage: parsed.assistantMessage as unknown as TrajectoryStep["assistantMessage"],
      turn,
      firstStepStatus:
        modelCallStatus === "non_retryable_model_error" || modelCallStatus === "retryable_model_provider_error_exhausted" ? "model_error" : "ok",
    };
  } catch {
    return undefined;
  }
}

async function readTurnTrace(path: string): Promise<PiAgentTurnTrace | undefined> {
  if (!existsSync(path)) return undefined;
  try {
    const parsed = JSON.parse(await readFile(path, "utf8")) as unknown;
    return isPiAgentTurnTrace(parsed) ? parsed : undefined;
  } catch {
    return undefined;
  }
}

async function hasExhaustedSandboxInfraRetry(path: string): Promise<boolean> {
  if (!existsSync(path)) return false;
  try {
    const parsed = JSON.parse(await readFile(path, "utf8")) as unknown;
    if (!Array.isArray(parsed)) return false;
    return parsed.some((event) => isRecord(event) && event.kind === "sandbox_infrastructure_retry" && event.retrying === false);
  } catch {
    return false;
  }
}

async function readModelRetryStatus(path: string): Promise<SandboxModelCallStatus | undefined> {
  if (!existsSync(path)) return undefined;
  try {
    const parsed = JSON.parse(await readFile(path, "utf8")) as unknown;
    if (!Array.isArray(parsed)) return undefined;
    for (let index = parsed.length - 1; index >= 0; index -= 1) {
      const event = parsed[index];
      if (!isRecord(event) || event.kind !== "sandbox_model_call_retry" || event.retrying !== false || !isModelCallStatusKind(event.outcome)) continue;
      return {
        status: event.outcome,
        attempts: typeof event.attempt === "number" ? event.attempt : 1,
        maxAttempts: typeof event.maxAttempts === "number" ? event.maxAttempts : 1,
        artifactPath: path,
        ...(typeof event.message === "string" ? { message: event.message } : {}),
      };
    }
    return undefined;
  } catch {
    return undefined;
  }
}

function firstDuplicateTurnIndex(turns: SandboxTurnRecord[]): string | undefined {
  const seen = new Set<number>();
  for (const turn of turns) {
    if (seen.has(turn.turnIndex)) return `duplicate turn index ${turn.turnIndex}`;
    seen.add(turn.turnIndex);
  }
  return undefined;
}

function isCompletedOrTested(record: SandboxTrajectoryRecord): boolean {
  return record.status === "completed" || record.testsPassed !== undefined || record.testExitCode !== undefined;
}

function isInfrastructureFailureStatus(status: string): boolean {
  return status === "turn_error" || status === "test_error";
}

function isModelCallStatusKind(value: unknown): value is SandboxModelCallStatus["status"] {
  return value === "retryable_model_provider_error_retried" || value === "retryable_model_provider_error_exhausted" || value === "non_retryable_model_error";
}

function modelRetryTurnNumber(record: SandboxTrajectoryRecord, steps: TrajectoryStep[]): number {
  const latest = latestStep(steps);
  if (latest?.firstStepStatus === "model_error" && latest.turn.turnIndex === record.turns - 1) return Math.max(1, record.turns);
  return Math.max(1, record.turns + 1);
}

function latestStep(steps: TrajectoryStep[]): TrajectoryStep | undefined {
  return steps.at(-1);
}

function isRepairableModelProviderFailure(step: TrajectoryStep): boolean {
  if (step.turn.modelCallStatus?.status === "retryable_model_provider_error_exhausted") return true;
  if (step.turn.modelCallStatus?.status === "non_retryable_model_error") return false;
  if (step.firstStepStatus !== "model_error") return false;
  const classification = classifyModelTurnError({
    messages: [],
    events: [],
    assistantMessage: step.assistantMessage,
    terminal: false,
    stopReason: step.turn.stopReason,
    toolCallCount: step.turn.toolCallCount,
    toolErrorCount: step.turn.toolErrorCount,
    hadModelError: true,
    hadToolError: step.turn.toolErrorCount > 0,
    trace: {} as SandboxOneTurnResult["trace"],
  });
  return classification?.retryable === true;
}

function preTurnSnapshotsFromSteps(steps: TrajectoryStep[]): SnapshotRef[] {
  return steps.map((step) => ({ snapshotId: step.turn.parentSnapshotId, depth: step.turn.turnIndex }));
}

function modelCallsForTurn(turn: SandboxTurnRecord): number {
  return turn.modelCallStatus?.attempts ?? 1;
}

function parseSandboxTurnRecord(value: unknown, artifactsRoot: string, runIdentity: ExistingRunIdentity | undefined): SandboxTurnRecord | undefined {
  if (!isRecord(value)) return undefined;
  if (
    typeof value.pathId !== "string" ||
    typeof value.turn !== "number" ||
    typeof value.parentSnapshot !== "string" ||
    typeof value.snapshot !== "string" ||
    !isRecord(value.model) ||
    typeof value.terminal !== "boolean" ||
    typeof value.toolCalls !== "number" ||
    typeof value.toolErrors !== "number" ||
    typeof value.durationMs !== "number"
  ) {
    return undefined;
  }

  const model = parseModelRef(value.model);
  if (model === undefined) return undefined;

  const artifactDir = join(artifactsRoot, value.pathId, `turn-${String(value.turn).padStart(3, "0")}`);
  return {
    schemaVersion: 1,
    kind: "sandbox_turn",
    runId: runIdentity?.runId ?? "",
    task: runIdentity?.task ?? { environment: "", taskId: "" },
    trajectoryId: value.pathId,
    policy: value.pathId === "baseline" ? "baseline" : "suffix_owner",
    turnIndex: value.turn - 1,
    depth: value.turn,
    parentSnapshotId: value.parentSnapshot,
    snapshotId: value.snapshot,
    model,
    terminal: value.terminal,
    ...(typeof value.stop === "string" ? { stopReason: value.stop } : {}),
    toolCallCount: value.toolCalls,
    toolErrorCount: value.toolErrors,
    ...(isRecord(value.usage) ? { usage: value.usage as unknown as SandboxTurnRecord["usage"] } : {}),
    ...(isRecord(value.modelCall) ? { modelCallStatus: modelCallStatusFromPublic(value.modelCall, join(artifactDir, "model_retries.json")) } : {}),
    durationMs: value.durationMs,
    artifactDir,
    eventsPath: join(artifactDir, "events.jsonl"),
    tracePath: join(artifactDir, "trace.json"),
  };
}

function parseSandboxTrajectoryRecord(value: unknown, artifactsRoot: string, runIdentity: ExistingRunIdentity | undefined): SandboxTrajectoryRecord | undefined {
  if (!isRecord(value)) return undefined;
  if (
    typeof value.pathId !== "string" ||
    typeof value.status !== "string" ||
    typeof value.startSnapshot !== "string" ||
    typeof value.finalSnapshot !== "string" ||
    typeof value.turns !== "number" ||
    typeof value.modelAttempts !== "number" ||
    typeof value.durationMs !== "number"
  ) {
    return undefined;
  }
  const test = isRecord(value.test) ? value.test : undefined;
  const branchModel = parseModelRef(value.branchModel);
  return {
    schemaVersion: 1,
    kind: "sandbox_trajectory",
    runId: runIdentity?.runId ?? "",
    task: runIdentity?.task ?? { environment: "", taskId: "" },
    trajectoryId: value.pathId,
    policy: value.pathType === "baseline" || value.pathId === "baseline" ? "baseline" : "suffix_owner",
    status: value.status as SandboxTrajectoryRecord["status"],
    startSnapshotId: value.startSnapshot,
    finalSnapshotId: value.finalSnapshot,
    turns: value.turns,
    modelCalls: value.modelAttempts,
    bestModel: runIdentity?.baselineModel ?? { provider: "", model: "" },
    ...(typeof value.branchFromTurn === "number" ? { substitutionTurnIndex: value.branchFromTurn - 1 } : {}),
    ...(branchModel === undefined ? {} : { substitutionModel: branchModel }),
    ...(typeof test?.passed === "boolean" ? { testsPassed: test.passed } : {}),
    ...(test !== undefined && (typeof test.exitCode === "number" || test.exitCode === null) ? { testExitCode: test.exitCode } : {}),
    testArtifactDir: join(artifactsRoot, value.pathId, "test"),
    durationMs: value.durationMs,
  };
}

function parseTaskRef(value: unknown): TaskRef | undefined {
  if (!isRecord(value) || typeof value.environment !== "string" || typeof value.taskId !== "string") return undefined;
  if (!isRecord(value.metadata)) return { environment: value.environment, taskId: value.taskId };
  return { environment: value.environment, taskId: value.taskId, metadata: value.metadata as JsonObject };
}

function parseModelRef(value: unknown): SandboxTurnRecord["model"] | undefined {
  if (!isRecord(value) || typeof value.provider !== "string" || typeof value.model !== "string") return undefined;
  const thinkingLevel = typeof value.thinkingLevel === "string" && isSandboxThinkingLevel(value.thinkingLevel) ? value.thinkingLevel : undefined;
  return {
    provider: value.provider,
    model: value.model,
    ...(thinkingLevel === undefined ? {} : { thinkingLevel }),
  };
}

function modelCallStatusFromPublic(value: Record<string, unknown>, artifactPath: string): SandboxModelCallStatus | undefined {
  if (!isModelCallStatusKind(value.status) || typeof value.attempts !== "number" || typeof value.maxAttempts !== "number") return undefined;
  return {
    status: value.status,
    attempts: value.attempts,
    maxAttempts: value.maxAttempts,
    artifactPath,
    ...(typeof value.message === "string" ? { message: value.message } : {}),
  };
}

function isPiAgentTurnTrace(value: unknown): value is PiAgentTurnTrace {
  return (
    isRecord(value) &&
    value.kind === "pi_agent_core_turn_trace" &&
    isRecord(value.input) &&
    isRecord(value.assistantMessage) &&
    Array.isArray(value.messagesAfterTurn) &&
    typeof value.hadModelError === "boolean"
  );
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}
