export interface SandboxExecParams {
  mode?: "text" | undefined;
  workdir?: string | undefined;
  timeoutMs?: number | undefined;
  env?: Record<string, string> | undefined;
}

export interface SandboxTextReader {
  readText(): Promise<string>;
}

export interface SandboxProcess {
  stdout: SandboxTextReader;
  stderr: SandboxTextReader;
  wait(): Promise<number>;
}

export interface SandboxFileStat {
  type: string;
}

export interface SandboxDirectoryEntry {
  name: string;
  type: string;
}

export interface SandboxFilesystem {
  stat(path: string): Promise<SandboxFileStat>;
  listFiles(path: string): Promise<SandboxDirectoryEntry[]>;
  readBytes(path: string): Promise<Uint8Array>;
  readText(path: string): Promise<string>;
  writeText(content: string, path: string): Promise<void>;
  makeDirectory(path: string, options?: { createParents?: boolean | undefined }): Promise<void>;
}

export interface SandboxHandle {
  /** Provider-assigned sandbox identifier, when the backend exposes one. */
  readonly sandboxId?: string | undefined;
  filesystem: SandboxFilesystem;
  exec(command: string[], params?: SandboxExecParams): Promise<SandboxProcess>;
  terminate(): Promise<void>;
  /** Public URLs of the sandbox's tunneled ports, when the backend has them. */
  tunnels?(): Promise<Record<number, { url: string }>>;
}

export {
  DEFAULT_BASE_SNAPSHOT_HEARTBEAT_INTERVAL_MS,
  DEFAULT_BASE_SNAPSHOT_STALE_WARNING_MS,
} from "./defaults.js";

const BASE_SNAPSHOT_FAILURE_PROGRESS = Symbol("baseSnapshotFailureProgress");

export type BaseSnapshotProgressPhase =
  | "creating_sandbox"
  | "uploading_working_directory"
  | "running_setup_command"
  | "writing_state"
  | "snapshotting_filesystem"
  | "completed"
  | "failed";

export type BaseSnapshotProgressEventType =
  | "phase_started"
  | "heartbeat"
  | "stale_warning"
  | "phase_completed"
  | "setup_output"
  | "completed"
  | "failed";

export interface BaseSnapshotProgressEvent {
  schemaVersion: 1;
  kind: "sandbox_base_snapshot_progress";
  eventType: BaseSnapshotProgressEventType;
  phase: BaseSnapshotProgressPhase;
  message: string;
  createdAt: string;
  elapsedMs: number;
  phaseElapsedMs: number;
  taskId?: string | undefined;
  artifactPath?: string | undefined;
  heartbeatIntervalMs?: number | undefined;
  staleWarningMs?: number | undefined;
  commandIndex?: number | undefined;
  commandCount?: number | undefined;
  commandSummary?: string | undefined;
  exitCode?: number | null | undefined;
  stdoutSnippet?: string | undefined;
  stderrSnippet?: string | undefined;
  snapshotId?: string | undefined;
}

export interface BaseSnapshotProgressOptions {
  taskId?: string | undefined;
  artifactPath?: string | undefined;
  heartbeatIntervalMs?: number | undefined;
  staleWarningMs?: number | undefined;
  onProgress?: ((event: BaseSnapshotProgressEvent) => void | Promise<void>) | undefined;
  nowMs?: (() => number) | undefined;
}

export interface CreateBaseSnapshotOptions {
  workingDir?: string | undefined;
  setupCommands?: string[] | undefined;
  uploadExcludes?: string[] | undefined;
  stateWriter?: (sandbox: SandboxHandle) => Promise<void>;
  progress?: BaseSnapshotProgressOptions | undefined;
  operationTimeoutMs?: number | undefined;
}

export interface SnapshotSandboxManager {
  // env replaces the sandbox's environment where the provider does not carry
  // the image's own (E2B); Modal images keep theirs and ignore it.
  createSandboxFromSnapshot(
    snapshotId: string,
    options?: { env?: Record<string, string> | undefined },
  ): Promise<SandboxHandle>;
  snapshot(sandbox: SandboxHandle): Promise<string>;
}

export interface TrajectoryRunManager extends SnapshotSandboxManager {
  createBaseSnapshot(options: CreateBaseSnapshotOptions): Promise<string>;
  snapshotExists(snapshotId: string): Promise<boolean>;
  close(): Promise<void>;
}

export function hasBaseSnapshotFailureProgress(error: unknown): boolean {
  return Boolean(error && typeof error === "object" && (error as Record<PropertyKey, unknown>)[BASE_SNAPSHOT_FAILURE_PROGRESS] === true);
}

export function markBaseSnapshotFailureProgress(error: unknown): Error {
  const marked = error instanceof Error ? error : new Error(String(error));
  Object.defineProperty(marked, BASE_SNAPSHOT_FAILURE_PROGRESS, {
    value: true,
    enumerable: false,
  });
  return marked;
}
