import { appendJsonl } from "../storage/json.js";
import { nowIso } from "../utils/time.js";
import { readRootSnapshotCacheEntry, writeRootSnapshotCacheEntry } from "../sandbox/rootSnapshotCache.js";
import { writeState } from "./nodeState.js";
import { emitProgress } from "./progress.js";
import type { TrajectoryRunManager, BaseSnapshotProgressEvent } from "../sandbox/runtime.js";
import { runProgressFromBaseSnapshot } from "./snapshotProgress.js";
import type { SandboxNodeState, SandboxRootSnapshotCacheResult, SandboxRunOptions } from "./types.js";
import type { TrajectoryArtifacts } from "./trajectoryArtifacts.js";
import { writeRootSnapshotArtifact } from "./trajectoryArtifacts.js";

export async function resolveRootSnapshot(options: {
  run: SandboxRunOptions;
  manager: TrajectoryRunManager;
  rootState: SandboxNodeState;
  uploadExcludes: string[];
  artifacts: Pick<TrajectoryArtifacts, "outDir" | "baseSnapshotProgressPath" | "rootPath">;
  runId: string;
}): Promise<{ rootSnapshotId: string; cacheResult: SandboxRootSnapshotCacheResult }> {
  const cache = options.run.rootSnapshotCache;
  if (cache !== undefined) {
    const hit = await readRootSnapshotCacheEntry(cache);
    if (hit !== undefined && (await options.manager.snapshotExists(hit.rootSnapshotId))) {
      await emitSyntheticBaseSnapshotProgress({
        run: options.run,
        baseSnapshotProgressPath: options.artifacts.baseSnapshotProgressPath,
        outDir: options.artifacts.outDir,
        message: "reusing base snapshot from cache",
        snapshotId: hit.rootSnapshotId,
      });
      const result = {
        rootSnapshotId: hit.rootSnapshotId,
        cacheResult: {
          status: "hit" as const,
          cachePath: cache.cachePath,
          key: cache.key,
          rootSnapshotId: hit.rootSnapshotId,
          entryCreatedAt: hit.createdAt,
          expiresAt: hit.expiresAt,
        },
      };
      await writeRootSnapshotRecord({ ...options, ...result });
      return result;
    }
    if (hit !== undefined) {
      await emitProgress(options.run, {
        phase: "creating_base_snapshot",
        message: "cached base snapshot is unavailable; rebuilding",
        artifactDir: options.artifacts.outDir,
        setupProgressPath: options.artifacts.baseSnapshotProgressPath,
      });
    }
  }

  await emitProgress(options.run, {
    phase: "creating_base_snapshot",
    message: "creating base snapshot",
    artifactDir: options.artifacts.outDir,
    setupProgressPath: options.artifacts.baseSnapshotProgressPath,
  });
  const rootSnapshotId = await options.manager.createBaseSnapshot({
    workingDir: options.run.workingDir,
    setupCommands: options.run.setupCommands,
    uploadExcludes: options.uploadExcludes,
    stateWriter: async (sandbox) => writeState(sandbox, options.rootState),
    progress: {
      taskId: options.run.task.taskId,
      artifactPath: options.artifacts.baseSnapshotProgressPath,
      heartbeatIntervalMs: options.run.setupHeartbeatIntervalMs,
      staleWarningMs: options.run.setupStaleWarningMs,
      onProgress: async (event) => {
        await appendJsonl(options.artifacts.baseSnapshotProgressPath, stripProgressArtifactPath(event));
        await emitProgress(
          options.run,
          runProgressFromBaseSnapshot(event, options.artifacts.baseSnapshotProgressPath, options.artifacts.outDir),
        );
      },
    },
    operationTimeoutMs: options.run.sandboxOperationTimeoutMs,
  });

  const cacheResult = await writeCacheMissResult({ run: options.run, rootSnapshotId });
  await writeRootSnapshotRecord({ ...options, rootSnapshotId, cacheResult });
  return { rootSnapshotId, cacheResult };
}

async function writeCacheMissResult(options: {
  run: SandboxRunOptions;
  rootSnapshotId: string;
}): Promise<SandboxRootSnapshotCacheResult> {
  const cache = options.run.rootSnapshotCache;
  if (cache === undefined) return { status: "disabled" };

  const createdAt = nowIso();
  try {
    const entry = await writeRootSnapshotCacheEntry({
      cache,
      rootSnapshotId: options.rootSnapshotId,
      ttlMs: options.run.sandbox.snapshotTtlMs ?? null,
      createdAt,
    });
    return {
      status: "miss",
      cachePath: cache.cachePath,
      key: cache.key,
      rootSnapshotId: options.rootSnapshotId,
      entryCreatedAt: entry.createdAt,
      expiresAt: entry.expiresAt,
    };
  } catch {
    return {
      status: "miss",
      cachePath: cache.cachePath,
      key: cache.key,
      rootSnapshotId: options.rootSnapshotId,
    };
  }
}

async function writeRootSnapshotRecord(options: {
  artifacts: Pick<TrajectoryArtifacts, "rootPath" | "baseSnapshotProgressPath">;
  runId: string;
  rootSnapshotId: string;
  cacheResult: SandboxRootSnapshotCacheResult;
}): Promise<void> {
  await writeRootSnapshotArtifact(options.artifacts, {
    schemaVersion: 1,
    kind: "base_snapshot",
    runId: options.runId,
    snapshotId: options.rootSnapshotId,
    rootSnapshotId: options.rootSnapshotId,
    createdAt: nowIso(),
    cache: compactCacheResult(options.cacheResult),
  });
}

async function emitSyntheticBaseSnapshotProgress(options: {
  run: SandboxRunOptions;
  baseSnapshotProgressPath: string;
  outDir: string;
  message: string;
  snapshotId?: string | undefined;
}): Promise<void> {
  const createdAt = nowIso();
  const event: BaseSnapshotProgressEvent = {
    schemaVersion: 1,
    kind: "sandbox_base_snapshot_progress",
    eventType: "completed",
    phase: "completed",
    message: options.message,
    createdAt,
    elapsedMs: 0,
    phaseElapsedMs: 0,
    taskId: options.run.task.taskId,
    snapshotId: options.snapshotId,
  };
  await appendJsonl(options.baseSnapshotProgressPath, stripProgressArtifactPath(event));
  await emitProgress(options.run, runProgressFromBaseSnapshot(event, options.baseSnapshotProgressPath, options.outDir));
}

function stripProgressArtifactPath(event: BaseSnapshotProgressEvent): BaseSnapshotProgressEvent {
  const { artifactPath: _artifactPath, ...rest } = event;
  return rest;
}

function compactCacheResult(cache: SandboxRootSnapshotCacheResult): SandboxRootSnapshotCacheResult {
  return {
    status: cache.status,
    ...(cache.key === undefined ? {} : { key: cache.key }),
    ...(cache.rootSnapshotId === undefined ? {} : { rootSnapshotId: cache.rootSnapshotId }),
    ...(cache.entryCreatedAt === undefined ? {} : { entryCreatedAt: cache.entryCreatedAt }),
    ...(cache.expiresAt === undefined ? {} : { expiresAt: cache.expiresAt }),
  };
}
