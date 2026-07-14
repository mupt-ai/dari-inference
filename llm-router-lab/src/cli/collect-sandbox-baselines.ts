#!/usr/bin/env node
import { readFile } from "node:fs/promises";
import { basename, dirname, join, relative, resolve } from "node:path";
import { isMainModule } from "./main-module.js";
import { assertKnownFlags, booleanFlag, numberFlag, parseCli, requiredStringFlag, stringListFlag, stringValueFlag, type Flags } from "./args.js";
import { DEFAULT_SANDBOX_OPERATION_TIMEOUT_MS, DEFAULT_UPLOAD_EXCLUDES } from "../sandbox/defaults.js";
import {
  DEFAULT_BASE_SNAPSHOT_HEARTBEAT_INTERVAL_MS,
  DEFAULT_BASE_SNAPSHOT_STALE_WARNING_MS,
} from "../sandbox/defaults.js";
import { resolveUploadExcludes } from "../sandbox/uploadExcludes.js";
import { hashJson } from "../utils/hash.js";
import { parseModelSpec } from "../models/modelRegistry.js";
import { defaultRunId } from "../utils/ids.js";
import { formatErrorForLog, ProgressLogger } from "../utils/progressLogger.js";
import { loadTaskBundle } from "../tasks/bundle.js";
import { modalConfigForFlags, sandboxProviderForFlags } from "./sandbox-flags.js";
import { runBaselineBatch, type BaselineBatchTask } from "./collect/baseline-batch.js";
import {
  DEFAULT_COLLECT_MAX_TURNS,
  DEFAULT_COLLECT_MODEL_TIMEOUT_MS,
  DEFAULT_COLLECT_TASK_CONCURRENCY,
  DEFAULT_COLLECT_TEST_TIMEOUT_MS,
  DEFAULT_COLLECT_TOOL_TIMEOUT_MS,
} from "./collect/defaults.js";

const COLLECT_SANDBOX_BASELINES_FLAGS = [
  "task-bundle",
  "tasks-file",
  "best-model",
  "out-dir",
  "run-id",
  "max-turns",
  "task-concurrency",
  "rerun-completed",
  "setup-only",
  "keep-debug-artifacts",
  "sandbox-provider",
  "no-progress",
  "verbose",
] as const;

async function main(): Promise<void> {
  const parsed = parseCli(["collect-sandbox-baselines", ...process.argv.slice(2)]);
  assertKnownFlags(parsed.flags, COLLECT_SANDBOX_BASELINES_FLAGS, "collect:sandbox-baselines");
  const explicitRunId = stringValueFlag(parsed.flags, "run-id");
  const defaultBatchRunId = explicitRunId ?? defaultRunId("sandbox_baselines");
  const outDir = resolve(stringValueFlag(parsed.flags, "out-dir") ?? join("runs", defaultBatchRunId));
  const runId = explicitRunId ?? basename(outDir);
  const verbose = booleanFlag(parsed.flags, "verbose");
  const logger = new ProgressLogger({
    title: "Sandbox baseline collection",
    stream: process.stderr,
    enabled: !booleanFlag(parsed.flags, "no-progress"),
    verbose,
  });

  try {
    const bundlePaths = await bundlePathsForFlags(parsed.flags);
    if (bundlePaths.length === 0) throw new Error("Provide at least one --task-bundle or a --tasks-file");
    const bestModel = parseModelSpec(requiredStringFlag(parsed.flags, "best-model"));
    const sandboxProvider = sandboxProviderForFlags(parsed.flags);
    const uploadExcludes = resolveUploadExcludes([...DEFAULT_UPLOAD_EXCLUDES]);
    const modal = modalConfigForFlags(parsed.flags, "/");

    const tasks: BaselineBatchTask[] = [];
    const seenTaskIds = new Set<string>();
    for (const bundlePath of bundlePaths) {
      const bundle = await loadTaskBundle(bundlePath);
      if (seenTaskIds.has(bundle.id)) throw new Error(`Duplicate task bundle id: ${bundle.id}`);
      seenTaskIds.add(bundle.id);
      const taskModal = { ...modal, baseImage: bundle.runtime.image, workdir: bundle.runtime.workdir };
      tasks.push({
        taskId: bundle.id,
        index: tasks.length,
        prepare: async () => ({
          bundle,
          modal: taskModal,
          setupCommands: [],
          setupFingerprint: hashJson({ sandboxProvider, setupCommands: [], sandbox: { provider: sandboxProvider, modal: taskModal } }),
          bundlePath: relativeBundlePath(outDir, bundle.manifestPath),
        }),
      });
    }

    const outcome = await runBaselineBatch({
      outDir,
      runId,
      tasks,
      bestModel,
      maxTurns: numberFlag(parsed.flags, "max-turns") ?? DEFAULT_COLLECT_MAX_TURNS,
      sandboxProvider,
      modal,
      modelTimeoutMs: DEFAULT_COLLECT_MODEL_TIMEOUT_MS,
      toolTimeoutMs: DEFAULT_COLLECT_TOOL_TIMEOUT_MS,
      testTimeoutMs: DEFAULT_COLLECT_TEST_TIMEOUT_MS,
      sandboxOperationTimeoutMs: DEFAULT_SANDBOX_OPERATION_TIMEOUT_MS,
      setupProgress: {
        heartbeatIntervalMs: DEFAULT_BASE_SNAPSHOT_HEARTBEAT_INTERVAL_MS,
        staleWarningMs: DEFAULT_BASE_SNAPSHOT_STALE_WARNING_MS,
      },
      taskConcurrency: positiveIntegerFlag(parsed.flags, "task-concurrency") ?? DEFAULT_COLLECT_TASK_CONCURRENCY,
      uploadExcludes,
      skipExisting: !booleanFlag(parsed.flags, "rerun-completed"),
      setupOnly: booleanFlag(parsed.flags, "setup-only"),
      keepDebugArtifacts: booleanFlag(parsed.flags, "keep-debug-artifacts"),
      logger,
      verbose,
    });
    process.stdout.write(`${JSON.stringify({ kind: "sandbox_baselines_batch_result", ...outcome.finalFields }, null, 2)}\n`);
    if (outcome.failed > 0) process.exitCode = 1;
  } catch (error) {
    logger.error(formatErrorForLog(error, { verbose }));
    process.exitCode = 1;
  } finally {
    logger.close();
  }
}

async function bundlePathsForFlags(flags: Flags): Promise<string[]> {
  const bundles = stringListFlag(flags, "task-bundle").map((path) => resolve(path));
  const tasksFile = stringValueFlag(flags, "tasks-file");
  if (tasksFile !== undefined) {
    const baseDir = dirname(resolve(tasksFile));
    const lines = (await readFile(tasksFile, "utf8"))
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter((line) => line.length > 0 && !line.startsWith("#"));
    for (const line of lines) {
      const path = parseTasksFileLine(line);
      bundles.push(resolve(baseDir, path));
    }
  }
  return [...new Set(bundles)];
}

function parseTasksFileLine(line: string): string {
  if (!line.startsWith("{")) return line;
  const parsed = JSON.parse(line) as Record<string, unknown>;
  const path = parsed.taskBundle ?? parsed.bundlePath ?? parsed.path;
  if (typeof path !== "string" || path.length === 0) {
    throw new Error(`--tasks-file JSONL rows must have a taskBundle/bundlePath/path string, got: ${line}`);
  }
  return path;
}

function relativeBundlePath(outDir: string, manifestPath: string): string {
  const relativePath = relative(outDir, manifestPath);
  return relativePath.startsWith("..") ? manifestPath : relativePath;
}

function positiveIntegerFlag(flags: Flags, name: string): number | undefined {
  const value = numberFlag(flags, name);
  if (value === undefined) return undefined;
  if (!Number.isInteger(value) || value <= 0) throw new Error(`--${name} must be a positive integer`);
  return value;
}

if (isMainModule(import.meta.url)) {
  main().catch((error) => {
    process.stderr.write(`${formatErrorForLog(error, { verbose: process.argv.includes("--verbose") })}\n`);
    process.exit(1);
  });
}
