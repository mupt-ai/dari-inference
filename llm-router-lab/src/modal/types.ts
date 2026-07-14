import type {
  SandboxRootSnapshotCacheOptions,
  SandboxRunOptions,
  SandboxTestFile,
} from "../agent/types.js";
import type { JsonObject, ModelRef, TaskRef } from "../types.js";

export interface ModalSandboxConfig {
  appName: string;
  baseImage: string;
  environment?: string | undefined;
  timeoutMs?: number | undefined;
  idleTimeoutMs?: number | undefined;
  workdir: string;
  snapshotTtlMs?: number | null | undefined;
}

export interface ModalRunOptions {
  task: TaskRef;
  message: string;
  workingDir: string;
  outDir: string;
  modal: ModalSandboxConfig;
  setupCommands?: string[] | undefined;
  setupMetadata?: JsonObject | undefined;
  uploadExcludes?: string[] | undefined;
  testCommand: string;
  testFiles?: SandboxTestFile[] | undefined;
  maxTurns: number;
  modelTimeoutMs?: number | undefined;
  toolTimeoutMs?: number | undefined;
  testTimeoutMs?: number | undefined;
  modalOperationTimeoutMs?: number | undefined;
  setupHeartbeatIntervalMs?: number | undefined;
  setupStaleWarningMs?: number | undefined;
  runId?: string | undefined;
  rootSnapshotCache?: SandboxRootSnapshotCacheOptions | undefined;
  resumeFromExisting?: boolean | undefined;
  gradeTest?: SandboxRunOptions["gradeTest"] | undefined;
  onProgress?: SandboxRunOptions["onProgress"] | undefined;
}

export interface ModalBaselineOptions extends ModalRunOptions {
  bestModel: ModelRef;
}

export interface ModalForkOptions extends ModalRunOptions {
  bestModel: ModelRef;
  models: ModelRef[];
  forkSamplePct?: number | undefined;
  sandboxConcurrency?: number | undefined;
  forkTurns?: number[] | undefined;
  rerunCompleted?: boolean | undefined;
  runJobExclusive?: (<T>(job: () => Promise<T>) => Promise<T>) | undefined;
}
