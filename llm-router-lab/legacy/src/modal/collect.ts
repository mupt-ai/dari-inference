import { ModalSandboxManager } from "./ModalSandboxManager.js";
import { DEFAULT_MODAL_OPERATION_TIMEOUT_MS } from "./defaults.js";
import { normalizeTimeoutMs } from "./timeouts.js";
import { collectSandboxBaseline } from "../agent/baselineRun.js";
import { collectSandboxForks } from "../agent/forkRun.js";
import type { SandboxCollectRuntime } from "../agent/collectShared.js";
import type { SandboxBaselineOptions, SandboxBaselineResult, SandboxForkOptions, SandboxForkResult } from "../agent/types.js";
import type { TreeSearchSandboxManager } from "../sandbox/runtime.js";
import type { ModalBaselineOptions, ModalForkOptions, ModalRunOptions } from "./types.js";

export interface ModalCollectRuntime {
  manager?: TreeSearchSandboxManager | undefined;
  closeManager?: boolean | undefined;
}

export async function collectModalBaseline(options: ModalBaselineOptions, runtime: ModalCollectRuntime = {}): Promise<SandboxBaselineResult> {
  const { runOptions, collectRuntime } = modalRuntime(options, runtime);
  return await collectSandboxBaseline({ ...runOptions, bestModel: options.bestModel }, collectRuntime);
}

export async function collectModalForks(options: ModalForkOptions, runtime: ModalCollectRuntime = {}): Promise<SandboxForkResult> {
  const { runOptions, collectRuntime } = modalRuntime(options, runtime);
  return await collectSandboxForks(
    {
      ...runOptions,
      bestModel: options.bestModel,
      models: options.models,
      forkSamplePct: options.forkSamplePct,
      sandboxConcurrency: options.sandboxConcurrency,
      forkTurns: options.forkTurns,
      rerunCompleted: options.rerunCompleted,
      runJobExclusive: options.runJobExclusive,
    },
    collectRuntime,
  );
}

function modalRuntime(
  options: ModalRunOptions,
  runtime: ModalCollectRuntime,
): { runOptions: Omit<SandboxBaselineOptions, "bestModel"> & Omit<SandboxForkOptions, "bestModel" | "models">; collectRuntime: SandboxCollectRuntime } {
  const modalConfig = { ...options.modal, snapshotTtlMs: options.modal.snapshotTtlMs ?? null };
  const modalOperationTimeoutMs = normalizeTimeoutMs(
    options.modalOperationTimeoutMs ?? DEFAULT_MODAL_OPERATION_TIMEOUT_MS,
    "modal-operation-timeout-ms",
  );
  const manager = runtime.manager ?? new ModalSandboxManager(modalConfig, { operationTimeoutMs: modalOperationTimeoutMs });
  const closeManager = runtime.closeManager ?? runtime.manager === undefined;
  return {
    runOptions: {
      task: options.task,
      message: options.message,
      workingDir: options.workingDir,
      outDir: options.outDir,
      sandbox: modalConfig,
      setupCommands: options.setupCommands,
      setupMetadata: options.setupMetadata,
      uploadExcludes: options.uploadExcludes,
      testCommand: options.testCommand,
      testFiles: options.testFiles,
      maxTurns: options.maxTurns,
      modelTimeoutMs: options.modelTimeoutMs,
      toolTimeoutMs: options.toolTimeoutMs,
      testTimeoutMs: options.testTimeoutMs,
      sandboxOperationTimeoutMs: modalOperationTimeoutMs,
      setupHeartbeatIntervalMs: options.setupHeartbeatIntervalMs,
      setupStaleWarningMs: options.setupStaleWarningMs,
      runId: options.runId,
      rootSnapshotCache: options.rootSnapshotCache,
      resumeFromExisting: options.resumeFromExisting,
      gradeTest: options.gradeTest,
      onProgress: options.onProgress,
    },
    collectRuntime: { manager, closeManager },
  };
}
