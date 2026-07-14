import type { BaseSnapshotProgressEvent } from "../sandbox/runtime.js";
import type { SandboxRunProgressEvent } from "./types.js";

export function treeProgressFromBaseSnapshot(
  event: BaseSnapshotProgressEvent,
  setupProgressPath: string,
  artifactDir: string,
): SandboxRunProgressEvent {
  return {
    phase: "creating_base_snapshot",
    message: baseSnapshotProgressMessage(event),
    artifactDir,
    setupProgressPath,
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

export function baseSnapshotProgressMessage(event: BaseSnapshotProgressEvent): string {
  const phase = humanBaseSnapshotPhase(event.phase, event.commandIndex, event.commandCount);
  switch (event.eventType) {
    case "heartbeat":
      return `${phase} still running (${formatProgressDuration(event.elapsedMs)} elapsed, ${formatProgressDuration(event.phaseElapsedMs)} in phase)`;
    case "stale_warning":
      return `${phase} still running after ${formatProgressDuration(event.phaseElapsedMs)}; warning only, leaving sandbox setup running`;
    case "setup_output":
      return `${phase} finished with exit ${event.exitCode ?? "unknown"}; setup output snippet captured`;
    case "phase_completed":
      return `${phase} completed`;
    case "completed":
      return event.message;
    case "failed":
      return event.message;
    case "phase_started":
      return event.message;
  }
}

function humanBaseSnapshotPhase(
  phase: BaseSnapshotProgressEvent["phase"],
  commandIndex: number | undefined,
  commandCount: number | undefined,
): string {
  if (phase === "running_setup_command" && commandIndex !== undefined && commandCount !== undefined) {
    return `setup command ${commandIndex + 1}/${commandCount}`;
  }
  switch (phase) {
    case "creating_sandbox":
      return "sandbox creation";
    case "uploading_working_directory":
      return "working directory upload";
    case "running_setup_command":
      return "setup command";
    case "writing_state":
      return "root state write";
    case "snapshotting_filesystem":
      return "root filesystem snapshot";
    case "completed":
      return "base snapshot";
    case "failed":
      return "base snapshot";
  }
}

function formatProgressDuration(ms: number): string {
  const totalSeconds = Math.max(0, Math.floor(ms / 1000));
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;
  if (hours > 0) return `${hours}h ${minutes}m ${seconds}s`;
  if (minutes > 0) return `${minutes}m ${seconds}s`;
  return `${seconds}s`;
}
