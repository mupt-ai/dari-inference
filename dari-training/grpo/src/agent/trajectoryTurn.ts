import { createWriteStream } from "node:fs";
import { mkdir } from "node:fs/promises";
import { join } from "node:path";
import type { Writable } from "node:stream";
import { finished } from "node:stream/promises";
import type { AgentEvent } from "@earendil-works/pi-agent-core";
import { resolveModel } from "../models/modelRegistry.js";
import { ensureParent, writeJson } from "../storage/json.js";
import { serializeError } from "../utils/errors.js";
import { withTimeout } from "../utils/concurrency.js";
import { elapsedMs } from "../utils/time.js";
import type { ModelRef } from "../types.js";
import { runPiCoreSandboxTurn } from "./piAgentRunner.js";
import type { SandboxHandle } from "../sandbox/runtime.js";
import {
  DEFAULT_NODE_STATE_EXEC_FALLBACK_TIMEOUT_MS,
  DEFAULT_NODE_STATE_FILESYSTEM_READ_TIMEOUT_MS,
  createNextNodeState,
  prepareNodeStateForContinuation,
  readState,
  writeState,
  type ReadStateOptions,
} from "./nodeState.js";
import { emitProgress } from "./progress.js";
import { runStartCommands, terminateQuietly } from "../sandbox/sandboxOps.js";
import { sandboxCleanupTimeoutMs } from "../sandbox/timeouts.js";
import type { SandboxModelCallStatus, SandboxNodeState, SandboxOneTurnResult, SandboxPolicy, SandboxRunOptions } from "./types.js";
import type { ModelTurnSelection, SnapshotRef, TrajectorySandboxManager, TrajectoryStep } from "./trajectoryTypes.js";
import { DEFAULT_MODEL_CALL_RETRY_ATTEMPTS } from "./defaults.js";
import { DEFAULT_SANDBOX_INFRASTRUCTURE_RETRY_ATTEMPTS } from "../sandbox/defaults.js";
import {
  createSandboxInfrastructureRetryEvent,
  isRetryableSandboxInfrastructureError,
  sandboxInfrastructureRetryDelayMs,
  sleepSandboxInfrastructureRetry,
  type SandboxInfrastructureRetryEvent,
} from "../sandbox/infraRetry.js";
import {
  classifyModelTurnError,
  classifyThrownModelCallError,
  createSandboxModelCallRetryEvent,
  createSandboxModelCallStatus,
  modelCallRetryDelayMs,
  shortModelCallErrorMessage,
  sleepModelCallRetry,
  type ModelCallErrorClassification,
  type SandboxModelCallRetryEvent,
} from "./modelRetry.js";

export interface RunTrajectoryTurnOptions {
  manager: TrajectorySandboxManager;
  run: SandboxRunOptions;
  runId: string;
  trajectoryId: string;
  policy: SandboxPolicy;
  current: SnapshotRef;
  modelForTurn: (
    turnIndex: number,
    state: SandboxNodeState,
  ) => ModelRef | ModelTurnSelection | Promise<ModelRef | ModelTurnSelection>;
  artifactsRoot: string;
  /**
   * Live sandbox whose filesystem already matches `current.snapshotId`. Ownership
   * transfers to this call: it is either returned as `liveSandbox` on the result
   * or terminated before any retry that restores from the snapshot.
   */
  liveSandbox?: SandboxHandle | undefined;
}

export interface RunTrajectoryTurnResult {
  step?: TrajectoryStep | undefined;
  current: SnapshotRef;
  terminal: boolean;
  hadModelError: boolean;
  status?: "completed" | "model_error" | "turn_error" | undefined;
  testable: boolean;
  testSkipReason?: string | undefined;
  modelCallAttempts?: number | undefined;
  modelCallStatus?: SandboxModelCallStatus | undefined;
  /** Live sandbox whose state matches `current`; the caller owns termination. */
  liveSandbox?: SandboxHandle | undefined;
}

type RetryableTurnPhase = "createSandboxFromSnapshot" | "readState" | "writeState" | "snapshot";
type TurnPhase = RetryableTurnPhase | "modelSelection" | "agentTurn";

// Routed streams ignore the agent-core model argument; this only has to pass
// pi-agent-core setup before the shared runtime selects the real provider.
const ROUTED_AGENT_LOOP_MODEL_REF: ModelRef = {
  provider: "openai",
  model: "gpt-5.6-sol",
  thinkingLevel: "off",
};

class TrajectoryTurnAttemptError extends Error {
  constructor(
    readonly phase: TurnPhase,
    readonly cause: unknown,
    readonly modelCallAttempts = 0,
  ) {
    super(`Trajectory turn ${phase} failed: ${shortErrorMessage(cause)}`);
    this.name = "TrajectoryTurnAttemptError";
    if (cause instanceof Error && cause.stack !== undefined) this.stack = cause.stack;
  }
}

export async function runTrajectoryTurn(options: RunTrajectoryTurnOptions): Promise<RunTrajectoryTurnResult> {
  const artifactDir = join(options.artifactsRoot, options.trajectoryId, `turn-${String(options.current.depth + 1).padStart(3, "0")}`);
  const eventsPath = join(artifactDir, "events.jsonl");
  const tracePath = join(artifactDir, "trace.json");
  await mkdir(artifactDir, { recursive: true });

  await emitProgress(options.run, {
    phase: "running_turn",
    message: `running ${options.trajectoryId} turn ${options.current.depth + 1}`,
    trajectoryId: options.trajectoryId,
    policy: options.policy,
    turnIndex: options.current.depth,
    artifactDir,
  });

  const turnStarted = process.hrtime.bigint();
  const retryEvents: SandboxInfrastructureRetryEvent[] = [];
  let lastError: unknown;
  let failedAttemptModelCalls = 0;
  const runtime: TurnRuntime = {};
  // A provided live sandbox is only trustworthy for the first attempt; any
  // failure means its state may be mutated, so retries restore from snapshot.
  let initialSandbox = options.liveSandbox;
  for (let attempt = 1; attempt <= DEFAULT_SANDBOX_INFRASTRUCTURE_RETRY_ATTEMPTS; attempt += 1) {
    try {
      const attemptSandbox = initialSandbox;
      initialSandbox = undefined;
      const result = await runTrajectoryTurnAttempt(
        { ...options, liveSandbox: attemptSandbox },
        { artifactDir, eventsPath, tracePath, turnStarted },
        runtime,
      );
      result.modelCallAttempts = (result.modelCallAttempts ?? 0) + failedAttemptModelCalls;
      if (retryEvents.length > 0) await writeJson(join(artifactDir, "infra_retries.json"), retryEvents);
      return result;
    } catch (error) {
      lastError = error;
      if (error instanceof TrajectoryTurnAttemptError) failedAttemptModelCalls += error.modelCallAttempts;
      await writeJson(join(artifactDir, `failure-attempt-${String(attempt).padStart(3, "0")}.json`), serializeTurnAttemptError(error));
      const retrying = attempt < DEFAULT_SANDBOX_INFRASTRUCTURE_RETRY_ATTEMPTS && isRetryableTurnAttemptError(error);
      const delayMs = retrying ? sandboxInfrastructureRetryDelayMs(attempt) : undefined;
      retryEvents.push(
        createSandboxInfrastructureRetryEvent({
          operation: error instanceof TrajectoryTurnAttemptError ? `trajectory_turn.${error.phase}` : "trajectory_turn",
          attempt,
          maxAttempts: DEFAULT_SANDBOX_INFRASTRUCTURE_RETRY_ATTEMPTS,
          retrying,
          delayMs,
          error,
        }),
      );
      await writeJson(join(artifactDir, "infra_retries.json"), retryEvents);
      if (!retrying) break;
      await emitProgress(options.run, {
        phase: "running_turn",
        message: `retrying ${options.trajectoryId} turn ${options.current.depth + 1} after sandbox infrastructure failure (attempt ${attempt + 1}/${DEFAULT_SANDBOX_INFRASTRUCTURE_RETRY_ATTEMPTS})`,
        trajectoryId: options.trajectoryId,
        policy: options.policy,
        ...(runtime.selection === undefined ? {} : { model: requiredTurnModel(runtime) }),
        turnIndex: options.current.depth,
        artifactDir,
      });
      await sleepSandboxInfrastructureRetry(delayMs ?? 0);
    }
  }

  await writeJson(join(artifactDir, "failure.json"), serializeTurnAttemptError(lastError));
  return {
    current: options.current,
    terminal: false,
    hadModelError: false,
    status: "turn_error",
    testable: false,
    testSkipReason: "no child snapshot was produced for the failed turn",
    modelCallAttempts: failedAttemptModelCalls,
  };
}

async function runTrajectoryTurnAttempt(
  options: RunTrajectoryTurnOptions,
  paths: { artifactDir: string; eventsPath: string; tracePath: string; turnStarted: bigint },
  runtime: TurnRuntime,
): Promise<RunTrajectoryTurnResult> {
  let sandbox: SandboxHandle | undefined;
  let phase: TurnPhase = "createSandboxFromSnapshot";
  let modelCallAttempts = 0;
  // Transfers sandbox ownership to the returned result so `finally` keeps it alive.
  const releaseSandbox = (): SandboxHandle | undefined => {
    const released = sandbox;
    sandbox = undefined;
    return released;
  };
  try {
    const modelTurn = await runModelTurnWithRetries(options, paths, runtime, (nextPhase) => {
      phase = nextPhase;
    });
    modelCallAttempts = modelTurn.attempts;
    if (modelTurn.kind === "model_error_without_turn") {
      return {
        current: options.current,
        terminal: false,
        hadModelError: true,
        status: "model_error",
        testable: false,
        testSkipReason: testSkipReasonForModelCallStatus(modelTurn.modelCallStatus),
        modelCallAttempts: modelTurn.attempts,
        modelCallStatus: modelTurn.modelCallStatus,
      };
    }

    sandbox = modelTurn.sandbox;
    const state = modelTurn.state;
    const oneTurn = modelTurn.oneTurn;
    await writeEvents(paths.eventsPath, oneTurn.events);
    await writeJson(paths.tracePath, oneTurn.trace);

    const nextDepth = options.current.depth + 1;
    phase = "writeState";
    const nextState = prepareNodeStateForContinuation(
      createNextNodeState({ previous: state, messages: oneTurn.messages, depth: nextDepth }),
    );
    await withSandboxOperationTimeout(options.run, writeState(sandbox, nextState), {
      operation: "writeState",
      trajectoryId: options.trajectoryId,
      turnIndex: options.current.depth,
    });
    phase = "snapshot";
    const snapshotId = await options.manager.snapshot(sandbox);
    const turn = {
      schemaVersion: 1 as const,
      kind: "sandbox_turn" as const,
      runId: options.runId,
      task: options.run.task,
      trajectoryId: options.trajectoryId,
      policy: options.policy,
      turnIndex: options.current.depth,
      depth: nextDepth,
      parentSnapshotId: options.current.snapshotId,
      snapshotId,
      model: modelTurn.model,
      thinkingLevel: oneTurn.trace.thinkingLevel,
      terminal: oneTurn.terminal,
      stopReason: oneTurn.stopReason,
      toolCallCount: oneTurn.toolCallCount,
      toolErrorCount: oneTurn.toolErrorCount,
      usage: oneTurn.usage,
      modelCallStatus: modelTurn.modelCallStatus,
      durationMs: elapsedMs(paths.turnStarted),
      artifactDir: paths.artifactDir,
      eventsPath: paths.eventsPath,
      tracePath: paths.tracePath,
    };

    const step: TrajectoryStep = {
      input: oneTurn.trace.input,
      assistantMessage: oneTurn.assistantMessage,
      turn,
      firstStepStatus: oneTurn.hadModelError ? "model_error" : "ok",
    };
    if (oneTurn.hadModelError) {
      return {
        step,
        current: { snapshotId, depth: nextDepth },
        terminal: false,
        hadModelError: true,
        status: "model_error",
        testable: false,
        testSkipReason: testSkipReasonForModelCallStatus(modelTurn.modelCallStatus),
        modelCallAttempts: modelTurn.attempts,
        modelCallStatus: modelTurn.modelCallStatus,
        liveSandbox: releaseSandbox(),
      };
    }
    if (oneTurn.terminal) {
      return {
        step,
        current: { snapshotId, depth: nextDepth },
        terminal: true,
        hadModelError: false,
        status: "completed",
        testable: true,
        modelCallAttempts: modelTurn.attempts,
        liveSandbox: releaseSandbox(),
      };
    }
    return {
      step,
      current: { snapshotId, depth: nextDepth },
      terminal: false,
      hadModelError: false,
      testable: true,
      modelCallAttempts: modelTurn.attempts,
      liveSandbox: releaseSandbox(),
    };
  } catch (error) {
    throw new TrajectoryTurnAttemptError(phase, error, modelCallAttempts);
  } finally {
    if (sandbox !== undefined) await terminateQuietly(sandbox, sandboxCleanupTimeoutMs(options.run.sandboxOperationTimeoutMs));
  }
}

type ModelTurnWithRetriesResult =
  | {
      kind: "completed";
      model: ModelRef;
      sandbox: SandboxHandle;
      state: SandboxNodeState;
      oneTurn: SandboxOneTurnResult;
      attempts: number;
      modelCallStatus?: SandboxModelCallStatus | undefined;
    }
  | {
      kind: "model_error_without_turn";
      model: ModelRef;
      attempts: number;
      modelCallStatus: SandboxModelCallStatus;
    };

async function runModelTurnWithRetries(
  options: RunTrajectoryTurnOptions,
  paths: { artifactDir: string; eventsPath: string; tracePath: string },
  runtime: TurnRuntime,
  setPhase: (phase: TurnPhase) => void,
): Promise<ModelTurnWithRetriesResult> {
  const retryEventsPath = join(paths.artifactDir, "model_retries.json");
  const retryEvents: SandboxModelCallRetryEvent[] = [];
  let lastRetryableClassification: ModelCallErrorClassification | undefined;
  // A live sandbox matching the pre-turn snapshot may be reused for the first
  // attempt only; retries always restore a fresh sandbox from the snapshot.
  let providedSandbox = options.liveSandbox;

  for (let attempt = 1; attempt <= DEFAULT_MODEL_CALL_RETRY_ATTEMPTS; attempt += 1) {
    let sandbox: SandboxHandle | undefined;
    let attemptPhase: TurnPhase = "createSandboxFromSnapshot";
    try {
      attemptPhase = "createSandboxFromSnapshot";
      setPhase(attemptPhase);
      if (providedSandbox !== undefined) {
        sandbox = providedSandbox;
        providedSandbox = undefined;
      } else {
        sandbox = await withSandboxOperationTimeout(options.run, options.manager.createSandboxFromSnapshot(options.current.snapshotId), {
          operation: "createSandboxFromSnapshot",
          trajectoryId: options.trajectoryId,
          turnIndex: options.current.depth,
        });
        await runStartCommands(sandbox, options.run.startCommands, options.run.sandbox.workdir, options.run.sandboxOperationTimeoutMs);
      }
      attemptPhase = "readState";
      setPhase(attemptPhase);
      const state = prepareNodeStateForContinuation(
        await readState(sandbox, nodeStateReadOptions(options.run.sandboxOperationTimeoutMs)),
      );
      attemptPhase = "modelSelection";
      setPhase(attemptPhase);
      const selection = runtime.selection ?? normalizeModelTurnSelection(
        await options.modelForTurn(options.current.depth, state),
      );
      runtime.selection = selection;
      const model = agentLoopModelRef(selection);
      attemptPhase = "agentTurn";
      setPhase(attemptPhase);
      const oneTurn = await runPiCoreSandboxTurn({
        sandbox,
        workdir: options.run.sandbox.workdir,
        agentUser: options.run.agentUser,
        mcpServers: options.run.mcpServers,
        systemPrompt: state.instructions,
        messages: state.messages,
        model: resolveModel(model),
        modelRef: model,
        modelTimeoutMs: options.run.modelTimeoutMs,
        toolTimeoutMs: options.run.toolTimeoutMs,
        operationTimeoutMs: options.run.sandboxOperationTimeoutMs,
        thinkingLevel: model.thinkingLevel,
        turnTimeoutMs: turnTimeoutMs(options.run),
        promptCacheScope: {
          runId: options.runId,
          task: options.run.task,
          trajectoryId: options.trajectoryId,
        },
        streamFn: selection.streamFn,
        resolvedModelRef: selection.resolvedModelRef,
      });

      const classification = classifyModelTurnError(oneTurn);
      if (classification === undefined) {
        return {
          kind: "completed",
          model: oneTurn.trace.model,
          sandbox,
          state,
          oneTurn,
          attempts: attempt,
          ...(retryEvents.length === 0
            ? {}
            : {
                modelCallStatus: createSandboxModelCallStatus({
                  status: "retryable_model_provider_error_retried",
                  attempts: attempt,
                  maxAttempts: DEFAULT_MODEL_CALL_RETRY_ATTEMPTS,
                  artifactPath: retryEventsPath,
                  classification: lastRetryableClassification,
                }),
              }),
        };
      }

      const finalAttempt = attempt >= DEFAULT_MODEL_CALL_RETRY_ATTEMPTS;
      if (classification.retryable && !finalAttempt) {
        lastRetryableClassification = classification;
        const attemptPaths = modelAttemptPaths(paths.artifactDir, attempt);
        await writeEvents(attemptPaths.eventsPath, oneTurn.events);
        await writeJson(attemptPaths.tracePath, oneTurn.trace);
        const delayMs = modelCallRetryDelayMs(attempt);
        retryEvents.push(
          createSandboxModelCallRetryEvent({
            outcome: "retryable_model_provider_error_retried",
            attempt,
            maxAttempts: DEFAULT_MODEL_CALL_RETRY_ATTEMPTS,
            retrying: true,
            model: oneTurn.trace.model,
            classification,
            delayMs,
            eventsPath: attemptPaths.eventsPath,
            tracePath: attemptPaths.tracePath,
          }),
        );
        await writeJson(retryEventsPath, retryEvents);
        await emitModelRetryProgress(options, oneTurn.trace.model, paths.artifactDir, attempt + 1, `retrying after model-provider error: ${shortModelCallErrorMessage(classification)}`);
        await terminateQuietly(sandbox, sandboxCleanupTimeoutMs(options.run.sandboxOperationTimeoutMs));
        sandbox = undefined;
        await sleepModelCallRetry(delayMs);
        continue;
      }

      const status = classification.retryable ? "retryable_model_provider_error_exhausted" : "non_retryable_model_error";
      retryEvents.push(
        createSandboxModelCallRetryEvent({
          outcome: status,
          attempt,
          maxAttempts: DEFAULT_MODEL_CALL_RETRY_ATTEMPTS,
          retrying: false,
          model: oneTurn.trace.model,
          classification,
          eventsPath: paths.eventsPath,
          tracePath: paths.tracePath,
        }),
      );
      await writeJson(retryEventsPath, retryEvents);
      if (classification.retryable) {
        await emitModelRetryProgress(options, oneTurn.trace.model, paths.artifactDir, attempt, `giving up after exhausted model-provider retries: ${shortModelCallErrorMessage(classification)}`);
      }
      return {
        kind: "completed",
        model: oneTurn.trace.model,
        sandbox,
        state,
        oneTurn,
        attempts: attempt,
        modelCallStatus: createSandboxModelCallStatus({
          status,
          attempts: attempt,
          maxAttempts: DEFAULT_MODEL_CALL_RETRY_ATTEMPTS,
          artifactPath: retryEventsPath,
          classification,
        }),
      };
    } catch (error) {
      if (sandbox !== undefined) {
        await terminateQuietly(sandbox, sandboxCleanupTimeoutMs(options.run.sandboxOperationTimeoutMs));
        sandbox = undefined;
      }
      if (attemptPhase !== "agentTurn") throw error;
      const classification = classifyThrownModelCallError(error);
      if (classification === undefined) throw error;

      const finalAttempt = attempt >= DEFAULT_MODEL_CALL_RETRY_ATTEMPTS;
      if (classification.retryable && !finalAttempt) {
        lastRetryableClassification = classification;
        const delayMs = modelCallRetryDelayMs(attempt);
        retryEvents.push(
          createSandboxModelCallRetryEvent({
            outcome: "retryable_model_provider_error_retried",
            attempt,
            maxAttempts: DEFAULT_MODEL_CALL_RETRY_ATTEMPTS,
            retrying: true,
            model: requiredTurnModel(runtime),
            classification,
            delayMs,
            error,
          }),
        );
        await writeJson(retryEventsPath, retryEvents);
        await emitModelRetryProgress(options, requiredTurnModel(runtime), paths.artifactDir, attempt + 1, `retrying after model-provider error: ${shortModelCallErrorMessage(classification)}`);
        await sleepModelCallRetry(delayMs);
        continue;
      }

      const status = classification.retryable ? "retryable_model_provider_error_exhausted" : "non_retryable_model_error";
      retryEvents.push(
        createSandboxModelCallRetryEvent({
          outcome: status,
          attempt,
          maxAttempts: DEFAULT_MODEL_CALL_RETRY_ATTEMPTS,
          retrying: false,
          model: requiredTurnModel(runtime),
          classification,
          error,
        }),
      );
      await writeJson(retryEventsPath, retryEvents);
      if (classification.retryable) {
        await emitModelRetryProgress(options, requiredTurnModel(runtime), paths.artifactDir, attempt, `giving up after exhausted model-provider retries: ${shortModelCallErrorMessage(classification)}`);
      }
      return {
        kind: "model_error_without_turn",
        model: requiredTurnModel(runtime),
        attempts: attempt,
        modelCallStatus: createSandboxModelCallStatus({
          status,
          attempts: attempt,
          maxAttempts: DEFAULT_MODEL_CALL_RETRY_ATTEMPTS,
          artifactPath: retryEventsPath,
          classification,
        }),
      };
    }
  }

  throw new Error("model retry loop ended without a turn result");
}

function modelAttemptPaths(artifactDir: string, attempt: number): { eventsPath: string; tracePath: string } {
  const prefix = `model-attempt-${String(attempt).padStart(3, "0")}`;
  return {
    eventsPath: join(artifactDir, `${prefix}.events.jsonl`),
    tracePath: join(artifactDir, `${prefix}.trace.json`),
  };
}

async function emitModelRetryProgress(
  options: RunTrajectoryTurnOptions,
  model: ModelRef,
  artifactDir: string,
  attempt: number,
  message: string,
): Promise<void> {
  await emitProgress(options.run, {
    phase: "running_turn",
    message: `${message} (${options.trajectoryId} turn ${options.current.depth + 1}, attempt ${attempt}/${DEFAULT_MODEL_CALL_RETRY_ATTEMPTS})`,
    trajectoryId: options.trajectoryId,
    policy: options.policy,
    model,
    turnIndex: options.current.depth,
    artifactDir,
  });
}

interface TurnRuntime {
  selection?: ModelTurnSelection | undefined;
}

function requiredTurnModel(runtime: TurnRuntime): ModelRef {
  if (runtime.selection === undefined) {
    throw new Error("Trajectory model call failed before selecting a model");
  }
  return runtime.selection.resolvedModelRef?.() ?? runtime.selection.modelRef;
}

function normalizeModelTurnSelection(
  selection: ModelRef | ModelTurnSelection,
): ModelTurnSelection {
  return "modelRef" in selection ? selection : { modelRef: selection };
}

function agentLoopModelRef(selection: ModelTurnSelection): ModelRef {
  return selection.streamFn === undefined
    ? selection.modelRef
    : ROUTED_AGENT_LOOP_MODEL_REF;
}

function testSkipReasonForModelCallStatus(status: SandboxModelCallStatus | undefined): string {
  if (status?.status === "retryable_model_provider_error_exhausted") return "trajectory ended with an exhausted retryable model-provider error";
  if (status?.status === "non_retryable_model_error") return "trajectory ended with a non-retryable model error";
  return "trajectory ended with a model error";
}

async function writeEvents(path: string, events: AgentEvent[]): Promise<void> {
  await ensureParent(path);
  const stream = createWriteStream(path, { encoding: "utf8" });
  try {
    for (const event of events) {
      if (!stream.write(`${JSON.stringify(event)}\n`)) await onceDrain(stream);
    }
    stream.end();
    await finished(stream);
  } catch (error) {
    stream.destroy();
    throw error;
  }
}

async function onceDrain(stream: Writable): Promise<void> {
  await new Promise<void>((resolve, reject) => {
    const cleanup = () => {
      stream.off("drain", onDrain);
      stream.off("error", onError);
    };
    const onDrain = () => {
      cleanup();
      resolve();
    };
    const onError = (error: Error) => {
      cleanup();
      reject(error);
    };
    stream.once("drain", onDrain);
    stream.once("error", onError);
  });
}

async function withSandboxOperationTimeout<T>(
  options: SandboxRunOptions,
  operation: PromiseLike<T>,
  details: { operation: string; trajectoryId: string; turnIndex: number },
): Promise<T> {
  return await withTimeout(
    operation,
    options.sandboxOperationTimeoutMs,
    `Sandbox operation timed out: ${details.operation} for ${details.trajectoryId} turn ${details.turnIndex + 1}`,
    details,
  );
}

function turnTimeoutMs(options: SandboxRunOptions): number | undefined {
  return maxDefined([options.sandboxOperationTimeoutMs, options.modelTimeoutMs, options.toolTimeoutMs]);
}

function nodeStateReadOptions(operationTimeoutMs: number | undefined): ReadStateOptions {
  const filesystemReadTimeoutMs =
    operationTimeoutMs === undefined
      ? DEFAULT_NODE_STATE_FILESYSTEM_READ_TIMEOUT_MS
      : Math.min(DEFAULT_NODE_STATE_FILESYSTEM_READ_TIMEOUT_MS, Math.max(1, Math.floor(operationTimeoutMs / 3)));
  return {
    totalTimeoutMs: operationTimeoutMs,
    filesystemReadTimeoutMs,
    fallbackCommandTimeoutMs: DEFAULT_NODE_STATE_EXEC_FALLBACK_TIMEOUT_MS,
  };
}

function maxDefined(values: Array<number | undefined>): number | undefined {
  const defined = values.filter((value): value is number => value !== undefined);
  if (defined.length === 0) return undefined;
  return Math.max(...defined);
}

function isRetryableTurnAttemptError(error: unknown): boolean {
  if (!(error instanceof TrajectoryTurnAttemptError)) return isRetryableSandboxInfrastructureError(error);
  if (error.phase === "agentTurn") return false;
  return isRetryableSandboxInfrastructureError(error.cause);
}

function serializeTurnAttemptError(error: unknown): ReturnType<typeof serializeError> & {
  phase?: TurnPhase;
  modelCallAttempts?: number;
  cause?: ReturnType<typeof serializeError>;
} {
  const serialized = serializeError(error);
  if (!(error instanceof TrajectoryTurnAttemptError)) return serialized;
  return {
    ...serialized,
    phase: error.phase,
    modelCallAttempts: error.modelCallAttempts,
    cause: serializeError(error.cause),
  };
}

function shortErrorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}
