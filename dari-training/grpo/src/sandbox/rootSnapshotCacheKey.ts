import { join } from "node:path";

import type { ModalSandboxConfig } from "../modal/types.js";
import { DEFAULT_AGENT_INSTRUCTIONS } from "../agent/defaults.js";
import type { SandboxRootSnapshotCacheOptions } from "../agent/types.js";
import { resolveUploadExcludes } from "./uploadExcludes.js";
import type { ResolvedTaskBundle } from "../tasks/bundle.js";
import type { JsonObject } from "../types.js";
import { hashDirectoryContents, hashJson } from "../utils/hash.js";
import { runCommand } from "../utils/process.js";

export function rootSnapshotCachePath(outDir: string): string {
  return join(outDir, ".root-snapshot-cache.json");
}

export async function buildRootSnapshotCache(options: {
  cachePath: string;
  task: ResolvedTaskBundle["task"];
  workingDir: string | undefined;
  message: string;
  instructions?: string | undefined;
  modal: ModalSandboxConfig;
  setupCommands: string[];
  setupMetadata?: JsonObject | undefined;
  uploadExcludes: string[];
}): Promise<SandboxRootSnapshotCacheOptions> {
  const keyDetails = await rootSnapshotCacheKeyDetails(options);
  return {
    cachePath: options.cachePath,
    key: hashJson(keyDetails),
    keyDetails,
  };
}

async function rootSnapshotCacheKeyDetails(options: {
  task: ResolvedTaskBundle["task"];
  workingDir: string | undefined;
  message: string;
  instructions?: string | undefined;
  modal: ModalSandboxConfig;
  setupCommands: string[];
  setupMetadata?: JsonObject | undefined;
  uploadExcludes: string[];
}): Promise<JsonObject> {
  const taskMetadata = options.task.metadata ?? {};
  const repoMetadata = options.workingDir === undefined ? null : await repoCacheMetadata(options.workingDir);
  const snapshotTtlMs = options.modal.snapshotTtlMs ?? null;
  const setupMetadata = options.setupMetadata ?? null;
  const repo = jsonString(taskMetadata.repo) ?? jsonString(options.setupMetadata?.repo) ?? null;
  const baseCommit = jsonString(taskMetadata.base_commit) ?? null;
  const environmentSetupCommit = jsonString(taskMetadata.environment_setup_commit) ?? null;
  const version = jsonString(taskMetadata.version) ?? jsonString(options.setupMetadata?.version) ?? null;
  const uploadExcludes = resolveUploadExcludes(options.uploadExcludes);

  return {
    schemaVersion: 1,
    kind: "swebench_root_snapshot_cache_key",
    task: {
      environment: options.task.environment,
      taskId: options.task.taskId,
      repo,
      version,
      baseCommit,
      environmentSetupCommit,
    },
    repoState: repoMetadata,
    setup: {
      pythonSetupMetadataHash: hashJson(setupMetadata),
      setupCommandsHash: hashJson(options.setupCommands),
      setupCommandCount: options.setupCommands.length,
    },
    sandbox: {
      provider: "modal",
      snapshotTtlMs,
      snapshotTtlSemantics: snapshotTtlMs === null ? "no_expiration" : "expires_after_ms",
      modal: {
        appName: options.modal.appName,
        environment: options.modal.environment ?? null,
        baseImage: options.modal.baseImage,
        workdir: options.modal.workdir,
      },
    },
    upload: {
      uploadExcludesHash: hashJson(uploadExcludes),
      uploadExcludeCount: uploadExcludes.length,
    },
    rootState: {
      taskHash: hashJson(options.task),
      messageHash: hashJson(options.message),
      instructionsHash: hashJson(options.instructions ?? DEFAULT_AGENT_INSTRUCTIONS),
    },
  };
}

async function repoCacheMetadata(workingDir: string): Promise<JsonObject> {
  const [gitHead, gitStatusHash, repoContentsHash] = await Promise.all([
    gitOutput(workingDir, ["rev-parse", "HEAD"]),
    gitOutput(workingDir, ["status", "--porcelain=v1", "-z", "--untracked-files=all"]).then((status) =>
      status === null ? null : hashJson(status),
    ),
    hashDirectoryContents(workingDir, { skipDirectoryNames: [".git"] }),
  ]);
  return {
    contentsHash: repoContentsHash,
    gitHead,
    gitStatusHash,
    gitDirectorySemantics: ".git is not byte-hashed; gitHead and gitStatusHash capture checkout state while repo contents hash captures files uploaded from the worktree",
  };
}

async function gitOutput(cwd: string, args: string[]): Promise<string | null> {
  try {
    const result = await runCommand("git", ["-C", cwd, ...args], { check: false, timeoutMs: 30_000 });
    if (result.exitCode !== 0) return null;
    return result.stdout.trim();
  } catch {
    return null;
  }
}

function jsonString(value: unknown): string | undefined {
  return typeof value === "string" && value.length > 0 ? value : undefined;
}
