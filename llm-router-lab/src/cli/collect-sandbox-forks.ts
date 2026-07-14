#!/usr/bin/env node
import { readFile } from "node:fs/promises";
import { resolve } from "node:path";
import { isMainModule } from "./main-module.js";
import { assertKnownFlags, booleanFlag, numberFlag, parseCli, requiredStringFlag, stringListFlag, stringValueFlag, type Flags } from "./args.js";
import {
  DEFAULT_BASE_SNAPSHOT_HEARTBEAT_INTERVAL_MS,
  DEFAULT_BASE_SNAPSHOT_STALE_WARNING_MS,
} from "../sandbox/defaults.js";
import { normalizeForkSamplePct, normalizeForkSandboxConcurrency } from "../agent/collectShared.js";
import { parseModelSpecs } from "../models/modelRegistry.js";
import { formatErrorForLog, ProgressLogger } from "../utils/progressLogger.js";
import { parseSandboxProvider } from "../sandbox/providers.js";
import { runForkBatch } from "./collect/fork-batch.js";

const COLLECT_SANDBOX_FORKS_FLAGS = [
  "run-dir",
  "models",
  "task-id",
  "task-ids-file",
  "fork-sample-pct",
  "sandbox-concurrency",
  "rerun-completed",
  "forks-file",
  "prune-debug-artifacts",
  "sandbox-provider",
  "no-progress",
  "verbose",
] as const;

async function main(): Promise<void> {
  const parsed = parseCli(["collect-sandbox-forks", ...process.argv.slice(2)]);
  assertKnownFlags(parsed.flags, COLLECT_SANDBOX_FORKS_FLAGS, "collect:sandbox-forks");
  const verbose = booleanFlag(parsed.flags, "verbose");
  const logger = new ProgressLogger({
    title: "Sandbox fork collection",
    stream: process.stderr,
    enabled: !booleanFlag(parsed.flags, "no-progress"),
    verbose,
  });

  try {
    const runDir = resolve(requiredStringFlag(parsed.flags, "run-dir"));
    const models = parseModelSpecs(requiredStringFlag(parsed.flags, "models"));
    if (models.length === 0) throw new Error("--models must list at least one candidate model in weak-to-strong order");
    const forks = await forksFileSelection(parsed.flags);
    const taskIds = await taskIdSelection(parsed.flags, forks);
    const sandboxProviderValue = stringValueFlag(parsed.flags, "sandbox-provider");
    const sandboxConcurrency = normalizeForkSandboxConcurrency(numberFlag(parsed.flags, "sandbox-concurrency"));

    const outcome = await runForkBatch({
      runDir,
      models,
      taskIds,
      forkSamplePct: normalizeForkSamplePct(numberFlag(parsed.flags, "fork-sample-pct")),
      sandboxConcurrency,
      rerunCompleted: booleanFlag(parsed.flags, "rerun-completed"),
      forkTurnsByTaskId: forks,
      pruneDebugArtifacts: booleanFlag(parsed.flags, "prune-debug-artifacts"),
      sandboxProviderOverride: sandboxProviderValue === undefined ? undefined : parseSandboxProvider(sandboxProviderValue),
      setupProgress: {
        heartbeatIntervalMs: DEFAULT_BASE_SNAPSHOT_HEARTBEAT_INTERVAL_MS,
        staleWarningMs: DEFAULT_BASE_SNAPSHOT_STALE_WARNING_MS,
      },
      logger,
      verbose,
    });
    process.stdout.write(`${JSON.stringify({ kind: "sandbox_forks_batch_result", ...outcome }, null, 2)}\n`);
    if (outcome.status !== "completed") process.exitCode = 1;
  } catch (error) {
    logger.error(formatErrorForLog(error, { verbose }));
    process.exitCode = 1;
  } finally {
    logger.close();
  }
}

async function taskIdSelection(flags: Flags, forks: Map<string, number[]> | undefined): Promise<string[] | undefined> {
  const taskIds = [...stringListFlag(flags, "task-id")];
  const taskIdsFile = stringValueFlag(flags, "task-ids-file");
  if (taskIdsFile !== undefined) {
    const lines = (await readFile(taskIdsFile, "utf8"))
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter((line) => line.length > 0 && !line.startsWith("#"));
    taskIds.push(...lines);
  }
  if (forks !== undefined) taskIds.push(...forks.keys());
  const unique = [...new Set(taskIds)];
  return unique.length === 0 ? undefined : unique;
}

/**
 * Optional explicit fork job list for retries / targeted backfills. JSONL rows:
 * { "taskId": "...", "turn": 4 } — turn is the 1-based baseline turn to fork.
 */
async function forksFileSelection(flags: Flags): Promise<Map<string, number[]> | undefined> {
  const forksFile = stringValueFlag(flags, "forks-file");
  if (forksFile === undefined) return undefined;
  const forks = new Map<string, number[]>();
  const lines = (await readFile(forksFile, "utf8"))
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line.length > 0 && !line.startsWith("#"));
  for (const line of lines) {
    const parsed = JSON.parse(line) as Record<string, unknown>;
    const taskId = parsed.taskId;
    const turn = parsed.turn;
    if (typeof taskId !== "string" || typeof turn !== "number" || !Number.isInteger(turn) || turn <= 0) {
      throw new Error(`--forks-file rows must be {"taskId": string, "turn": positive integer}, got: ${line}`);
    }
    const turns = forks.get(taskId) ?? [];
    turns.push(turn);
    forks.set(taskId, turns);
  }
  if (forks.size === 0) throw new Error("--forks-file has no fork jobs");
  return forks;
}

if (isMainModule(import.meta.url)) {
  main().catch((error) => {
    process.stderr.write(`${formatErrorForLog(error, { verbose: process.argv.includes("--verbose") })}\n`);
    process.exit(1);
  });
}
