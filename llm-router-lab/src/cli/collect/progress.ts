import { formatModelRef } from "../../models/modelRegistry.js";
import type { BaseSnapshotProgressEvent } from "../../sandbox/runtime.js";
import { baseSnapshotProgressMessage } from "../../agent/treeProgress.js";
import type { SandboxRunProgressEvent } from "../../agent/types.js";
import type { ModelRef } from "../../types.js";
import { formatDuration, ProgressLogger, truncate } from "../../utils/progressLogger.js";
import type { SandboxProvider } from "./types.js";

export interface ProgressContext {
  taskId: string;
  taskLabel: string;
  index: number;
  taskConcurrency: number;
  artifactDir: string;
  sandboxProvider: SandboxProvider;
}

export function createRunProgressHandler(
  logger: ProgressLogger,
  context: ProgressContext,
  appendStatus: (record: Record<string, unknown>) => Promise<void>,
): (event: SandboxRunProgressEvent) => Promise<void> {
  return async (event) => {
    const phase = runProgressPhase(event.phase, context.sandboxProvider);
    const artifactPath = event.testArtifactDir ?? event.artifactDir;
    const fields = {
      task: context.taskLabel,
      taskId: context.taskId,
      trajectory: event.trajectoryId,
      model: event.model === undefined ? undefined : modelForLog(event.model),
      turn: event.turnIndex === undefined ? undefined : event.turnIndex + 1,
      artifactPath,
      setupProgressPath: event.setupProgressPath,
      setupPhase: event.baseSnapshotPhase,
      setupEvent: event.baseSnapshotEventType,
      setupCommand:
        event.commandIndex === undefined || event.commandCount === undefined ? undefined : `${event.commandIndex + 1}/${event.commandCount}`,
      elapsed: event.elapsedMs === undefined ? undefined : formatDuration(event.elapsedMs),
      phaseElapsed: event.phaseElapsedMs === undefined ? undefined : formatDuration(event.phaseElapsedMs),
      testCommand: event.testCommand === undefined ? undefined : summarizeCommand(event.testCommand),
    };
    const isBaseSnapshotProgress = event.baseSnapshotEventType !== undefined;
    const shouldOnlyAppendStatus =
      context.taskConcurrency > 1 &&
      isBaseSnapshotProgress &&
      event.baseSnapshotEventType !== "failed" &&
      event.baseSnapshotEventType !== "stale_warning";

    if (shouldOnlyAppendStatus) {
      await appendStatus(statusRecordFromRunProgress(event, context));
      return;
    }
    logger.update({ phase, lastEvent: event.message });
    if (event.phase === "failed" || event.baseSnapshotEventType === "failed") {
      logger.update({ phase, lastEvent: event.message, latestError: event.message });
      logger.error(event.message, fields);
      await appendStatus(statusRecordFromRunProgress(event, context));
      return;
    }

    if (event.baseSnapshotEventType === "stale_warning") {
      logger.warn(event.message, fields);
    } else {
      logger.phase(phase, event.message, fields);
    }
    await appendStatus(statusRecordFromRunProgress(event, context));
  };
}

export function createSetupOnlyProgressHandler(
  logger: ProgressLogger,
  context: ProgressContext,
  appendStatus: (record: Record<string, unknown>) => Promise<void>,
): (event: BaseSnapshotProgressEvent) => Promise<void> {
  return async (event) => {
    const treeEvent = runProgressFromSetupOnlyEvent(event, context.artifactDir);
    await createRunProgressHandler(logger, context, appendStatus)(treeEvent);
  };
}

export function modelForLog(model: ModelRef): string {
  return formatModelRef(model);
}

function statusRecordFromRunProgress(event: SandboxRunProgressEvent, context: ProgressContext): Record<string, unknown> {
  return {
    event: event.baseSnapshotEventType === undefined ? `${context.sandboxProvider}_progress` : `${context.sandboxProvider}_base_snapshot_progress`,
    sandboxProvider: context.sandboxProvider,
    taskId: context.taskId,
    index: context.index,
    phase: event.phase,
    message: event.message,
    artifactPath: event.testArtifactDir ?? event.artifactDir,
    setupProgressPath: event.setupProgressPath,
    baseSnapshotPhase: event.baseSnapshotPhase,
    baseSnapshotEventType: event.baseSnapshotEventType,
    elapsedMs: event.elapsedMs,
    phaseElapsedMs: event.phaseElapsedMs,
    staleWarningMs: event.staleWarningMs,
    trajectoryId: event.trajectoryId,
    policy: event.policy,
    model: event.model === undefined ? undefined : modelForLog(event.model),
    turnIndex: event.turnIndex,
    commandIndex: event.commandIndex,
    commandCount: event.commandCount,
    commandSummary: event.commandSummary,
    exitCode: event.exitCode,
    stdoutSnippet: event.stdoutSnippet,
    stderrSnippet: event.stderrSnippet,
    testCommand: event.testCommand === undefined ? undefined : summarizeCommand(event.testCommand),
  };
}

function runProgressFromSetupOnlyEvent(event: BaseSnapshotProgressEvent, artifactDir: string): SandboxRunProgressEvent {
  return {
    phase: "creating_base_snapshot",
    message: baseSnapshotProgressMessage(event),
    artifactDir,
    setupProgressPath: event.artifactPath,
    baseSnapshotPhase: event.phase,
    baseSnapshotEventType: event.eventType,
    elapsedMs: event.elapsedMs,
    phaseElapsedMs: event.phaseElapsedMs,
    ...(event.commandIndex === undefined ? {} : { commandIndex: event.commandIndex }),
    ...(event.commandCount === undefined ? {} : { commandCount: event.commandCount }),
    ...(event.commandSummary === undefined ? {} : { commandSummary: event.commandSummary }),
    ...(event.exitCode === undefined ? {} : { exitCode: event.exitCode }),
    ...(event.stdoutSnippet === undefined ? {} : { stdoutSnippet: event.stdoutSnippet }),
    ...(event.stderrSnippet === undefined ? {} : { stderrSnippet: event.stderrSnippet }),
    ...(event.staleWarningMs === undefined ? {} : { staleWarningMs: event.staleWarningMs }),
  };
}

function runProgressPhase(phase: SandboxRunProgressEvent["phase"], provider: SandboxProvider): string {
  switch (phase) {
    case "creating_base_snapshot":
      return "creating base snapshot";
    case "running_trajectory":
      return "running model path";
    case "running_turn":
      return "running model turn";
    case "running_test":
      return "running verifier/test";
    case "writing_result":
      return "writing result";
    case "completed":
      return `${provider} collection complete`;
    case "failed":
      return `${provider} collection failed`;
  }
}

function summarizeCommand(command: string): string {
  const lines = command
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  const testLine = [...lines].reverse().find((line) => /\b(pytest|tox|nox|npm test|pnpm test|yarn test|go test|cargo test)\b/i.test(line));
  return truncate(testLine ?? lines[0] ?? "<empty>", 180);
}
