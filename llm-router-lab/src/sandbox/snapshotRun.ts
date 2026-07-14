import { mkdir, rm, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { appendJsonl, writeJson } from "../storage/jsonl.js";
import { serializeError } from "../utils/errors.js";
import { nowIso } from "../utils/time.js";
import { defaultRunId } from "../utils/ids.js";
import type { SerializedError } from "../types.js";
import type { SandboxHandle } from "./runtime.js";
import { runSandboxTextCommand } from "./sandboxOps.js";
import { DEFAULT_SANDBOX_OPERATION_TIMEOUT_MS } from "./defaults.js";
import { normalizeTimeoutMs, sandboxCleanupTimeoutMs } from "./timeouts.js";
import { withTimeout } from "../utils/concurrency.js";

export const SNAPSHOT_RUN_MANIFEST_FILE = "run.json";
export const SNAPSHOT_RUN_SANDBOX_FILE = "sandbox.json";
export const SNAPSHOT_RUN_STEPS_FILE = "steps.jsonl";
export const SNAPSHOT_RUN_SNAPSHOTS_FILE = "snapshots.jsonl";
export const SNAPSHOT_RUN_SUMMARY_FILE = "summary.json";
export const SNAPSHOT_RUN_STEPS_DIR = "steps";

/**
 * Minimal provider surface the snapshot runner needs: a way to materialize the
 * configured base environment (e.g. a Docker image), a way to resume an
 * existing snapshot or checkpoint, and a way to snapshot the current
 * filesystem state.
 */
export interface SnapshotRunSandboxManager {
  createSandboxFromBaseImage(): Promise<SandboxHandle>;
  createSandboxFromSnapshot(snapshotId: string): Promise<SandboxHandle>;
  snapshot(sandbox: SandboxHandle): Promise<string>;
}

/**
 * Reproducible start state for a snapshot run: either the manager's configured
 * base environment (Docker image / template — pass `image` so run artifacts
 * record what the sandbox was created from) or an existing snapshot ID
 * produced by a previous run, cache, or prepared task bundle.
 */
export type SandboxStartState = { kind: "base_environment"; image?: string | undefined } | { kind: "snapshot"; snapshotId: string };

export interface SnapshotRunStep {
  name: string;
  command: string;
}

/** Reference to a step by position and name, as used in summaries and results. */
export interface SnapshotRunStepRef {
  stepIndex: number;
  stepName: string;
}

export interface SnapshotRunOptions {
  manager: SnapshotRunSandboxManager;
  startState: SandboxStartState;
  steps: SnapshotRunStep[];
  workdir: string;
  outDir: string;
  runId?: string | undefined;
  /** Keep the sandbox alive after the run finishes or fails. Default: false (terminate). */
  keepSandboxOpen?: boolean | undefined;
  /** Snapshot the sandbox filesystem after each successful step. Default: true. */
  snapshotEveryStep?: boolean | undefined;
  stepTimeoutMs?: number | undefined;
  cleanupTimeoutMs?: number | undefined;
  onProgress?: ((event: SnapshotRunProgressEvent) => void | Promise<void>) | undefined;
  nowIso?: (() => string) | undefined;
}

export interface SnapshotRunProgressEvent {
  phase: "creating_sandbox" | "running_step" | "snapshotting" | "completed" | "failed";
  message: string;
  stepIndex?: number | undefined;
  stepName?: string | undefined;
  snapshotId?: string | undefined;
  sandboxId?: string | undefined;
}

export interface SnapshotRunSnapshotRecord {
  schemaVersion: 1;
  kind: "snapshot_run_snapshot";
  order: number;
  stepIndex: number;
  stepName: string;
  snapshotId: string;
  createdAt: string;
}

export interface SnapshotRunStepRecord {
  schemaVersion: 1;
  kind: "snapshot_run_step";
  event: "step_started" | "step_completed" | "step_failed" | "snapshot_created" | "snapshot_failed";
  stepIndex: number;
  stepName: string;
  command?: string | undefined;
  exitCode?: number | null | undefined;
  durationMs?: number | undefined;
  snapshotId?: string | undefined;
  artifactDir?: string | undefined;
  errorMessage?: string | undefined;
  createdAt: string;
}

export interface SnapshotRunSandboxRecord {
  schemaVersion: 1;
  kind: "snapshot_run_sandbox";
  sandboxId?: string | undefined;
  startState: SandboxStartState;
  createdAt: string;
  keptOpen: boolean | "pending";
  terminated: boolean;
  lastSnapshotId?: string | undefined;
  terminationError?: SerializedError | undefined;
  note: string;
}

export type SnapshotRunStatus = "completed" | "failed";

export interface SnapshotRunSummary {
  schemaVersion: 1;
  kind: "snapshot_run_summary";
  runId: string;
  status: SnapshotRunStatus;
  startedAt: string;
  finishedAt: string;
  stepsCompleted: number;
  stepCount: number;
  snapshotCount: number;
  keptOpen: boolean;
  sandboxId?: string | undefined;
  lastSnapshotId?: string | undefined;
  unsnapshottedStep?: SnapshotRunStepRef | undefined;
  error?: SerializedError | undefined;
}

export interface SnapshotRunResult {
  runId: string;
  status: SnapshotRunStatus;
  outDir: string;
  sandboxId?: string | undefined;
  keptOpen: boolean;
  stepsCompleted: number;
  stepCount: number;
  snapshotCount: number;
  /**
   * Most recent snapshot recorded in snapshots.jsonl — always a valid resume
   * point. Not necessarily the final filesystem state: a later step may have
   * mutated the sandbox without being checkpointed (see unsnapshottedStep) or
   * failed after mutating it (see status/error).
   */
  lastSnapshotId?: string | undefined;
  /** Set when a step mutated the sandbox but no snapshot of that state was recorded; the sandbox is kept open. */
  unsnapshottedStep?: SnapshotRunStepRef | undefined;
  snapshotsPath: string;
  stepsPath: string;
  summaryPath: string;
  sandboxInfoPath: string;
  error?: SerializedError | undefined;
}

/**
 * Everything one step reports back to the run driver. `runSnapshotStep` never throws:
 * each step yields exactly one failure cause (or none), so the driver has no
 * exception flow and no error-precedence rules to maintain.
 */
interface StepOutcome {
  /** The command ran and exited 0. */
  completed: boolean;
  /** Snapshot durably recorded in snapshots.jsonl for this step, if any. */
  snapshotId?: string | undefined;
  /** The sandbox holds this step's mutations and no snapshot captured them. */
  unsnapshotted: boolean;
  /** Set when the run must stop after this step. */
  failure?: SerializedError | undefined;
}

interface SnapshotRunContext {
  options: SnapshotRunOptions;
  runId: string;
  now: () => string;
  keepSandboxOpen: boolean;
  snapshotEveryStep: boolean;
  stepTimeoutMs: number;
  cleanupTimeoutMs: number;
  startedAt: string;
  manifestPath: string;
  stepsDir: string;
  stepsPath: string;
  snapshotsPath: string;
  summaryPath: string;
  sandboxInfoPath: string;
}

interface SnapshotRunState {
  status: SnapshotRunStatus;
  error: SerializedError | undefined;
  stepsCompleted: number;
  snapshotCount: number;
  lastSnapshotId: string | undefined;
  unsnapshottedStep: SnapshotRunStepRef | undefined;
  keptOpen: boolean;
  terminated: boolean;
  terminationError: SerializedError | undefined;
}

type StepRecordFields = Partial<Pick<SnapshotRunStepRecord, "command" | "exitCode" | "durationMs" | "snapshotId" | "artifactDir" | "errorMessage">>;

type SnapshotStepResult = { snapshotId: string; failure?: undefined } | { snapshotId?: undefined; failure: SerializedError };

type SandboxRecordFields = {
  keptOpen: boolean | "pending";
  terminated: boolean;
  lastSnapshotId?: string | undefined;
  terminationError?: SerializedError | undefined;
  note: string;
};

/**
 * Persistent-sandbox task execution: materializes one sandbox from a
 * reproducible start state and keeps it alive across all task steps —
 * cleanup happens once at end-of-run, never between states. The filesystem
 * is snapshotted after every step and all snapshot/step metadata is
 * persisted incrementally, so any intermediate state can be restored later
 * (via createSandboxFromSnapshot) and partial progress survives a failure.
 * When keepSandboxOpen is set, even end-of-run cleanup is skipped and the
 * sandbox is left running for inspection with its identifier written to
 * sandbox.json; the provider's session timeout still applies, so it will
 * not leak forever.
 *
 * Invalid timeout options throw synchronously, before any side effects.
 * After that the promise always resolves with a result (never rejects):
 * failures — including sandbox creation — are reported via `status`/`error`
 * and summary.json.
 */
export async function runSnapshotTask(options: SnapshotRunOptions): Promise<SnapshotRunResult> {
  const context = createSnapshotRunContext(options);
  const state = initialSnapshotRunState();

  await prepareSnapshotRunOutput(context, state);
  const sandbox = await createSnapshotRunSandbox(context, state);
  await runSnapshotSteps(context, state, sandbox);
  await finalizeSnapshotRunSandbox(context, state, sandbox);
  await writeSnapshotRunSummary(context, state, sandbox);
  await emitSnapshotRunCompletion(context, state, sandbox);

  return snapshotRunResult(context, state, sandbox);
}

export function stepDirName(stepIndex: number, name: string): string {
  const slug = name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 40);
  return `step-${String(stepIndex + 1).padStart(3, "0")}${slug.length === 0 ? "" : `-${slug}`}`;
}

function createSnapshotRunContext(options: SnapshotRunOptions): SnapshotRunContext {
  const stepTimeoutMs = normalizeTimeoutMs(options.stepTimeoutMs, "step-timeout-ms") ?? DEFAULT_SANDBOX_OPERATION_TIMEOUT_MS;
  const cleanupTimeoutMs = normalizeTimeoutMs(options.cleanupTimeoutMs, "cleanup-timeout-ms") ?? sandboxCleanupTimeoutMs(undefined);
  const runId = options.runId ?? defaultRunId("snapshot_run");
  const now = options.nowIso ?? nowIso;
  const outDir = options.outDir;

  return {
    options,
    runId,
    now,
    keepSandboxOpen: options.keepSandboxOpen ?? false,
    snapshotEveryStep: options.snapshotEveryStep ?? true,
    stepTimeoutMs,
    cleanupTimeoutMs,
    startedAt: now(),
    manifestPath: join(outDir, SNAPSHOT_RUN_MANIFEST_FILE),
    stepsDir: join(outDir, SNAPSHOT_RUN_STEPS_DIR),
    stepsPath: join(outDir, SNAPSHOT_RUN_STEPS_FILE),
    snapshotsPath: join(outDir, SNAPSHOT_RUN_SNAPSHOTS_FILE),
    summaryPath: join(outDir, SNAPSHOT_RUN_SUMMARY_FILE),
    sandboxInfoPath: join(outDir, SNAPSHOT_RUN_SANDBOX_FILE),
  };
}

function initialSnapshotRunState(): SnapshotRunState {
  return {
    status: "completed",
    error: undefined,
    stepsCompleted: 0,
    snapshotCount: 0,
    lastSnapshotId: undefined,
    unsnapshottedStep: undefined,
    keptOpen: false,
    terminated: false,
    terminationError: undefined,
  };
}

function recordFailure(state: SnapshotRunState, cause: SerializedError): void {
  state.status = "failed";
  state.error ??= cause;
}

async function prepareSnapshotRunOutput(context: SnapshotRunContext, state: SnapshotRunState): Promise<void> {
  try {
    await Promise.all([
      rm(context.stepsDir, { recursive: true, force: true }),
      rm(context.manifestPath, { force: true }),
      rm(context.stepsPath, { force: true }),
      rm(context.snapshotsPath, { force: true }),
      rm(context.sandboxInfoPath, { force: true }),
      rm(context.summaryPath, { force: true }),
    ]);
    await mkdir(context.stepsDir, { recursive: true });
    await Promise.all([writeFile(context.stepsPath, "", "utf8"), writeFile(context.snapshotsPath, "", "utf8")]);
    await writeJson(context.manifestPath, {
      schemaVersion: 1,
      kind: "snapshot_run_manifest",
      runId: context.runId,
      startState: context.options.startState,
      steps: context.options.steps,
      workdir: context.options.workdir,
      keepSandboxOpen: context.keepSandboxOpen,
      snapshotEveryStep: context.snapshotEveryStep,
      startedAt: context.startedAt,
    });
  } catch (setupError) {
    recordFailure(state, serializeError(setupError));
  }
}

async function createSnapshotRunSandbox(context: SnapshotRunContext, state: SnapshotRunState): Promise<SandboxHandle | undefined> {
  if (state.status !== "completed") return undefined;

  await emitSnapshotRunProgress(context, { phase: "creating_sandbox", message: startStateMessage(context.options.startState) });
  try {
    return context.options.startState.kind === "snapshot"
      ? await context.options.manager.createSandboxFromSnapshot(context.options.startState.snapshotId)
      : await context.options.manager.createSandboxFromBaseImage();
  } catch (createError) {
    recordFailure(state, serializeError(createError));
    return undefined;
  }
}

async function runSnapshotSteps(context: SnapshotRunContext, state: SnapshotRunState, sandbox: SandboxHandle | undefined): Promise<void> {
  if (sandbox === undefined) return;

  try {
    await writeSnapshotRunSandboxRecord(context, sandbox, { keptOpen: "pending", terminated: false, note: "Run in progress." });
    for (const [stepIndex, step] of context.options.steps.entries()) {
      const outcome = await runSnapshotStep(context, sandbox, stepIndex, step, state.snapshotCount + 1);
      applyStepOutcome(state, stepIndex, step, outcome);
      if (outcome.failure !== undefined) break;
    }
  } catch (recordError) {
    recordFailure(state, serializeError(recordError));
  }
}

function applyStepOutcome(state: SnapshotRunState, stepIndex: number, step: SnapshotRunStep, outcome: StepOutcome): void {
  if (outcome.completed) state.stepsCompleted += 1;
  if (outcome.snapshotId !== undefined) {
    state.snapshotCount += 1;
    state.lastSnapshotId = outcome.snapshotId;
  }
  if (outcome.unsnapshotted) state.unsnapshottedStep = { stepIndex, stepName: step.name };
  if (outcome.failure !== undefined) recordFailure(state, outcome.failure);
}

async function runSnapshotStep(
  context: SnapshotRunContext,
  sandbox: SandboxHandle,
  stepIndex: number,
  step: SnapshotRunStep,
  nextSnapshotOrder: number,
): Promise<StepOutcome> {
  const stepDir = join(context.stepsDir, stepDirName(stepIndex, step.name));
  let completed = false;
  let snapshotId: string | undefined;
  let unsnapshotted = false;

  try {
    await mkdir(stepDir, { recursive: true });
    await appendStepRecord(context, stepIndex, step, "step_started", { command: step.command, artifactDir: stepDir });
    await emitSnapshotRunProgress(context, {
      phase: "running_step",
      message: `running step ${stepIndex + 1}/${context.options.steps.length}: ${step.name}`,
      stepIndex,
      stepName: step.name,
      sandboxId: sandbox.sandboxId,
    });

    const stepStarted = Date.now();
    let execution: Awaited<ReturnType<typeof runSandboxTextCommand>>;
    try {
      execution = await withTimeout(
        runSandboxTextCommand(sandbox, step.command, context.options.workdir, context.stepTimeoutMs),
        context.stepTimeoutMs,
        `Step ${stepIndex + 1} (${step.name}) timed out`,
      );
    } catch (execError) {
      const failure = serializeError(execError);
      await appendStepRecord(context, stepIndex, step, "step_failed", {
        durationMs: Date.now() - stepStarted,
        artifactDir: stepDir,
        errorMessage: failure.message,
      }).catch(() => undefined);
      return { completed, snapshotId, unsnapshotted, failure };
    }

    const durationMs = Date.now() - stepStarted;
    if (execution.exitCode === 0) {
      completed = true;
      if (context.snapshotEveryStep) unsnapshotted = true;
    }
    await writeSnapshotStepArtifacts(context, stepDir, stepIndex, step, execution, durationMs);

    if (execution.exitCode !== 0) {
      const failure = { name: "SnapshotRunStepError", message: `Step ${stepIndex + 1} (${step.name}) failed with exit ${execution.exitCode}` };
      await appendStepRecord(context, stepIndex, step, "step_failed", { exitCode: execution.exitCode, durationMs, artifactDir: stepDir }).catch(
        () => undefined,
      );
      return { completed, snapshotId, unsnapshotted, failure };
    }
    await appendStepRecord(context, stepIndex, step, "step_completed", { exitCode: execution.exitCode, durationMs, artifactDir: stepDir });

    if (!context.snapshotEveryStep) return { completed, snapshotId, unsnapshotted };

    const snapshot = await snapshotCompletedStep(context, sandbox, stepIndex, step, nextSnapshotOrder);
    if (snapshot.failure !== undefined) return { completed, snapshotId, unsnapshotted, failure: snapshot.failure };
    snapshotId = snapshot.snapshotId;
    unsnapshotted = false;
    return { completed, snapshotId, unsnapshotted };
  } catch (unexpected) {
    return { completed, snapshotId, unsnapshotted, failure: serializeError(unexpected) };
  }
}

async function writeSnapshotStepArtifacts(
  context: SnapshotRunContext,
  stepDir: string,
  stepIndex: number,
  step: SnapshotRunStep,
  execution: Awaited<ReturnType<typeof runSandboxTextCommand>>,
  durationMs: number,
): Promise<void> {
  await writeFile(join(stepDir, "stdout.txt"), execution.stdout, "utf8");
  await writeFile(join(stepDir, "stderr.txt"), execution.stderr, "utf8");
  await writeJson(join(stepDir, "step.json"), {
    schemaVersion: 1,
    kind: "snapshot_run_step_result",
    stepIndex,
    stepName: step.name,
    command: step.command,
    exitCode: execution.exitCode,
    durationMs,
    createdAt: context.now(),
  });
}

async function snapshotCompletedStep(
  context: SnapshotRunContext,
  sandbox: SandboxHandle,
  stepIndex: number,
  step: SnapshotRunStep,
  nextSnapshotOrder: number,
): Promise<SnapshotStepResult> {
  await emitSnapshotRunProgress(context, {
    phase: "snapshotting",
    message: `snapshotting after step ${stepIndex + 1}/${context.options.steps.length}: ${step.name}`,
    stepIndex,
    stepName: step.name,
    sandboxId: sandbox.sandboxId,
  });

  let providerSnapshotId: string;
  try {
    providerSnapshotId = await context.options.manager.snapshot(sandbox);
  } catch (snapshotError) {
    const failure = serializeError(snapshotError);
    await appendStepRecord(context, stepIndex, step, "snapshot_failed", { errorMessage: failure.message }).catch(() => undefined);
    return { failure };
  }

  await appendJsonl<SnapshotRunSnapshotRecord>(context.snapshotsPath, {
    schemaVersion: 1,
    kind: "snapshot_run_snapshot",
    order: nextSnapshotOrder,
    stepIndex,
    stepName: step.name,
    snapshotId: providerSnapshotId,
    createdAt: context.now(),
  });
  await appendStepRecord(context, stepIndex, step, "snapshot_created", { snapshotId: providerSnapshotId }).catch(() => undefined);
  return { snapshotId: providerSnapshotId };
}

async function finalizeSnapshotRunSandbox(
  context: SnapshotRunContext,
  state: SnapshotRunState,
  sandbox: SandboxHandle | undefined,
): Promise<void> {
  if (sandbox === undefined) return;

  state.keptOpen = context.keepSandboxOpen || state.unsnapshottedStep !== undefined;
  if (!state.keptOpen) {
    await writeSnapshotRunSandboxRecord(context, sandbox, {
      keptOpen: false,
      terminated: false,
      lastSnapshotId: state.lastSnapshotId,
      note: "Terminating sandbox at end-of-run; if this note persists, the outcome of the termination attempt was not recorded.",
    }).catch(() => undefined);

    try {
      await withTimeout(sandbox.terminate(), context.cleanupTimeoutMs, "Sandbox termination timed out");
      state.terminated = true;
    } catch (terminateError) {
      state.terminationError = serializeError(terminateError);
    }
  }

  try {
    await writeSnapshotRunSandboxRecord(context, sandbox, {
      keptOpen: state.keptOpen,
      terminated: state.terminated,
      lastSnapshotId: state.lastSnapshotId,
      terminationError: state.terminationError,
      note: sandboxRecordNote({
        keepSandboxOpen: context.keepSandboxOpen,
        unsnapshottedStep: state.unsnapshottedStep,
        terminated: state.terminated,
      }),
    });
  } catch (recordWriteError) {
    recordFailure(state, serializeError(recordWriteError));
  }
}

async function writeSnapshotRunSummary(
  context: SnapshotRunContext,
  state: SnapshotRunState,
  sandbox: SandboxHandle | undefined,
): Promise<void> {
  try {
    await writeJson<SnapshotRunSummary>(context.summaryPath, {
      schemaVersion: 1,
      kind: "snapshot_run_summary",
      runId: context.runId,
      status: state.status,
      startedAt: context.startedAt,
      finishedAt: context.now(),
      stepsCompleted: state.stepsCompleted,
      stepCount: context.options.steps.length,
      snapshotCount: state.snapshotCount,
      keptOpen: state.keptOpen,
      sandboxId: sandbox?.sandboxId,
      lastSnapshotId: state.lastSnapshotId,
      unsnapshottedStep: state.unsnapshottedStep,
      error: state.error,
    });
  } catch (summaryError) {
    recordFailure(state, serializeError(summaryError));
  }
}

function snapshotRunResult(context: SnapshotRunContext, state: SnapshotRunState, sandbox: SandboxHandle | undefined): SnapshotRunResult {
  return {
    runId: context.runId,
    status: state.status,
    outDir: context.options.outDir,
    sandboxId: sandbox?.sandboxId,
    keptOpen: state.keptOpen,
    stepsCompleted: state.stepsCompleted,
    stepCount: context.options.steps.length,
    snapshotCount: state.snapshotCount,
    lastSnapshotId: state.lastSnapshotId,
    unsnapshottedStep: state.unsnapshottedStep,
    snapshotsPath: context.snapshotsPath,
    stepsPath: context.stepsPath,
    summaryPath: context.summaryPath,
    sandboxInfoPath: context.sandboxInfoPath,
    error: state.error,
  };
}

async function writeSnapshotRunSandboxRecord(context: SnapshotRunContext, sandbox: SandboxHandle, fields: SandboxRecordFields): Promise<void> {
  await writeJson<SnapshotRunSandboxRecord>(context.sandboxInfoPath, {
    schemaVersion: 1,
    kind: "snapshot_run_sandbox",
    sandboxId: sandbox.sandboxId,
    startState: context.options.startState,
    createdAt: context.startedAt,
    ...fields,
  });
}

async function appendStepRecord(
  context: SnapshotRunContext,
  stepIndex: number,
  step: SnapshotRunStep,
  event: SnapshotRunStepRecord["event"],
  fields: StepRecordFields = {},
): Promise<void> {
  await appendJsonl<SnapshotRunStepRecord>(context.stepsPath, {
    schemaVersion: 1,
    kind: "snapshot_run_step",
    event,
    stepIndex,
    stepName: step.name,
    createdAt: context.now(),
    ...fields,
  });
}

async function emitSnapshotRunProgress(context: SnapshotRunContext, event: SnapshotRunProgressEvent): Promise<void> {
  try {
    await context.options.onProgress?.(event);
  } catch {
    // Progress reporting must never fail the run.
  }
}

async function emitSnapshotRunCompletion(
  context: SnapshotRunContext,
  state: SnapshotRunState,
  sandbox: SandboxHandle | undefined,
): Promise<void> {
  const sandboxId = sandbox?.sandboxId;
  await emitSnapshotRunProgress(context, {
    phase: state.status === "completed" ? "completed" : "failed",
    message:
      state.status === "completed"
        ? `snapshot run completed (${state.snapshotCount} snapshot(s))${state.keptOpen ? `; sandbox left open: ${sandboxId ?? "unknown id"}` : ""}`
        : `snapshot run failed: ${state.error?.message ?? "unknown error"}${state.keptOpen ? `; sandbox left open: ${sandboxId ?? "unknown id"}` : ""}`,
    sandboxId,
  });
}

function sandboxRecordNote(fields: {
  keepSandboxOpen: boolean;
  unsnapshottedStep: SnapshotRunStepRef | undefined;
  terminated: boolean;
}): string {
  if (fields.unsnapshottedStep !== undefined) {
    return `Sandbox left running because step ${fields.unsnapshottedStep.stepIndex + 1} (${fields.unsnapshottedStep.stepName}) mutated the sandbox but no snapshot of that state was recorded; terminating would destroy the only copy. Snapshot manually or terminate when done.`;
  }
  if (fields.keepSandboxOpen) {
    return "Sandbox intentionally left running for manual inspection. It is only reclaimed by the provider session timeout; terminate it manually when done.";
  }
  if (!fields.terminated) {
    return "Sandbox termination failed; the provider sandbox may still be running until its session timeout. See terminationError.";
  }
  return "Sandbox terminated at end-of-run (default behavior).";
}

function startStateMessage(startState: SandboxStartState): string {
  return startState.kind === "snapshot"
    ? `creating sandbox from snapshot ${startState.snapshotId}`
    : "creating sandbox from base environment";
}
