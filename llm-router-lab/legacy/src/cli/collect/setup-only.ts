import { mkdir, readFile, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { ModalSandboxManager } from "../../modal/ModalSandboxManager.js";
import type { ModalSandboxConfig } from "../../modal/types.js";
import { RESULT_BASE_SNAPSHOT_FILE, RESULT_DEBUG_DIR, RESULT_MANIFEST_FILE, RESULT_SETUP_EVENTS_FILE } from "../../agent/treeArtifacts.js";
import type { BaseSnapshotProgressEvent } from "../../sandbox/runtime.js";
import { appendJsonl, writeJson } from "../../storage/jsonl.js";
import type { JsonObject } from "../../types.js";
import { nowIso } from "../../utils/time.js";
import type { SandboxProvider, SetupProgressConfig } from "./types.js";

export interface SetupOnlyResult {
  schemaVersion: 1;
  kind: "setup_only_result";
  rootSnapshotId: string;
  durationMs: number;
  artifactPath: string;
  setupProgressPath?: string | undefined;
}

export async function runSetupOnlyValidation(options: {
  workingDir: string;
  task: JsonObject | { environment: string; taskId: string; metadata?: JsonObject | undefined };
  sandboxProvider: SandboxProvider;
  modal: ModalSandboxConfig;
  outDir: string;
  setupCommands: string[];
  uploadExcludes: string[];
  setupMetadata?: JsonObject | undefined;
  setupProgress: SetupProgressConfig;
  operationTimeoutMs: number;
  preservePrimaryArtifacts?: boolean | undefined;
  onProgress?: ((event: BaseSnapshotProgressEvent) => Promise<void>) | undefined;
}): Promise<SetupOnlyResult> {
  await mkdir(options.outDir, { recursive: true });
  const started = process.hrtime.bigint();
  const manager = new ModalSandboxManager(options.modal, { operationTimeoutMs: options.operationTimeoutMs });
  const debugDir = join(options.outDir, RESULT_DEBUG_DIR);
  const preservePrimaryArtifacts = options.preservePrimaryArtifacts === true || (await readPrimaryManifestKind(options.outDir)) === "run_manifest";
  const setupOnlyDir = preservePrimaryArtifacts ? join(debugDir, "setup-only") : debugDir;
  const manifestPath = preservePrimaryArtifacts ? join(setupOnlyDir, RESULT_MANIFEST_FILE) : join(options.outDir, RESULT_MANIFEST_FILE);
  const setupProgressPath = join(setupOnlyDir, RESULT_SETUP_EVENTS_FILE);
  try {
    await mkdir(setupOnlyDir, { recursive: true });
    await writeFile(setupProgressPath, "", "utf8");
    await writeJson(manifestPath, {
      schemaVersion: 1,
      kind: "setup_only_manifest",
      createdAt: nowIso(),
      task: options.task,
      sandboxProvider: options.sandboxProvider,
      runtime: options.modal,
      setupCommands: options.setupCommands,
      setupMetadata: options.setupMetadata,
      timeouts: {
        sandboxOperationTimeoutMs: options.operationTimeoutMs,
      },
    });
    const rootSnapshotId = await manager.createBaseSnapshot({
      workingDir: options.workingDir,
      setupCommands: options.setupCommands,
      uploadExcludes: options.uploadExcludes,
      operationTimeoutMs: options.operationTimeoutMs,
      progress: {
        taskId: taskIdForSetupProgress(options.task),
        artifactPath: setupProgressPath,
        heartbeatIntervalMs: options.setupProgress.heartbeatIntervalMs,
        staleWarningMs: options.setupProgress.staleWarningMs,
        onProgress: async (event) => {
          await appendJsonl(setupProgressPath, stripProgressArtifactPath(event));
          await options.onProgress?.(event);
        },
      },
    });
    const durationMs = Number((process.hrtime.bigint() - started) / 1_000_000n);
    const artifactPath = join(setupOnlyDir, "setup-only.json");
    const result: SetupOnlyResult = {
      schemaVersion: 1,
      kind: "setup_only_result",
      rootSnapshotId,
      durationMs,
      artifactPath,
      setupProgressPath,
    };
    await writeJson(join(setupOnlyDir, RESULT_BASE_SNAPSHOT_FILE), {
      schemaVersion: 1,
      kind: "base_snapshot",
      snapshotId: rootSnapshotId,
      rootSnapshotId,
      createdAt: nowIso(),
    });
    await writeJson(artifactPath, result);
    return result;
  } finally {
    await manager.close();
  }
}

async function readPrimaryManifestKind(outDir: string): Promise<string | undefined> {
  try {
    const parsed = JSON.parse(await readFile(join(outDir, RESULT_MANIFEST_FILE), "utf8")) as unknown;
    return isRecord(parsed) && typeof parsed.kind === "string" ? parsed.kind : undefined;
  } catch {
    return undefined;
  }
}

function taskIdForSetupProgress(task: JsonObject | { environment: string; taskId: string; metadata?: JsonObject | undefined }): string | undefined {
  const taskId = task.taskId;
  return typeof taskId === "string" && taskId.length > 0 ? taskId : undefined;
}

function stripProgressArtifactPath(event: BaseSnapshotProgressEvent): BaseSnapshotProgressEvent {
  const { artifactPath: _artifactPath, ...rest } = event;
  return rest;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}
