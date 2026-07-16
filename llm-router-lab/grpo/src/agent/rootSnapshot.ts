import { appendJsonl } from "../storage/jsonl.js";
import { nowIso } from "../utils/time.js";
import { readRootSnapshotCacheEntry, writeRootSnapshotCacheEntry } from "../sandbox/rootSnapshotCache.js";
import { writeState } from "./nodeState.js";
import { emitProgress } from "./progress.js";
import type { TreeSearchSandboxManager, BaseSnapshotProgressEvent } from "../sandbox/runtime.js";
import { treeProgressFromBaseSnapshot } from "./treeProgress.js";
import type { SandboxNodeState, SandboxRootSnapshotCacheResult, SandboxRunOptions } from "./types.js";
import type { TreeSearchArtifacts } from "./treeArtifacts.js";
import { writeRootSnapshotArtifact } from "./treeArtifacts.js";

export async function resolveRootSnapshot(options: {
  search: SandboxRunOptions;
  manager: TreeSearchSandboxManager;
  rootState: SandboxNodeState;
  uploadExcludes: string[];
  artifacts: Pick<TreeSearchArtifacts, "outDir" | "baseSnapshotProgressPath" | "rootPath">;
  runId: string;
}): Promise<{ rootSnapshotId: string; cacheResult: SandboxRootSnapshotCacheResult }> {
  const cache = options.search.rootSnapshotCache;
  if (cache !== undefined) {
    const hit = await readRootSnapshotCacheEntry(cache);
    if (hit !== undefined && (await options.manager.snapshotExists(hit.rootSnapshotId))) {
      await emitSyntheticBaseSnapshotProgress({
        search: options.search,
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
      await emitProgress(options.search, {
        phase: "creating_base_snapshot",
        message: "cached base snapshot is unavailable; rebuilding",
        artifactDir: options.artifacts.outDir,
        setupProgressPath: options.artifacts.baseSnapshotProgressPath,
      });
    }
  }

  await emitProgress(options.search, {
    phase: "creating_base_snapshot",
    message: "creating base snapshot",
    artifactDir: options.artifacts.outDir,
    setupProgressPath: options.artifacts.baseSnapshotProgressPath,
  });
  const rootSnapshotId = await options.manager.createBaseSnapshot({
    workingDir: options.search.workingDir,
    setupCommands: options.search.setupCommands,
    uploadExcludes: options.uploadExcludes,
    stateWriter: async (sandbox) => writeState(sandbox, options.rootState),
    progress: {
      taskId: options.search.task.taskId,
      artifactPath: options.artifacts.baseSnapshotProgressPath,
      heartbeatIntervalMs: options.search.setupHeartbeatIntervalMs,
      staleWarningMs: options.search.setupStaleWarningMs,
      onProgress: async (event) => {
        await appendJsonl(options.artifacts.baseSnapshotProgressPath, stripProgressArtifactPath(event));
        await emitProgress(
          options.search,
          treeProgressFromBaseSnapshot(event, options.artifacts.baseSnapshotProgressPath, options.artifacts.outDir),
        );
      },
    },
    operationTimeoutMs: options.search.sandboxOperationTimeoutMs,
  });

  const cacheResult = await writeCacheMissResult({ search: options.search, rootSnapshotId });
  await writeRootSnapshotRecord({ ...options, rootSnapshotId, cacheResult });
  return { rootSnapshotId, cacheResult };
}

async function writeCacheMissResult(options: {
  search: SandboxRunOptions;
  rootSnapshotId: string;
}): Promise<SandboxRootSnapshotCacheResult> {
  const cache = options.search.rootSnapshotCache;
  if (cache === undefined) return { status: "disabled" };

  const createdAt = nowIso();
  try {
    const entry = await writeRootSnapshotCacheEntry({
      cache,
      rootSnapshotId: options.rootSnapshotId,
      ttlMs: options.search.sandbox.snapshotTtlMs ?? null,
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
  artifacts: Pick<TreeSearchArtifacts, "rootPath" | "baseSnapshotProgressPath">;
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
  search: SandboxRunOptions;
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
    taskId: options.search.task.taskId,
    snapshotId: options.snapshotId,
  };
  await appendJsonl(options.baseSnapshotProgressPath, stripProgressArtifactPath(event));
  await emitProgress(options.search, treeProgressFromBaseSnapshot(event, options.baseSnapshotProgressPath, options.outDir));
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
