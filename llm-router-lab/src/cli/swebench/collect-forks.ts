#!/usr/bin/env node
import { readFile } from "node:fs/promises";
import { resolve } from "node:path";
import { isMainModule } from "../main-module.js";
import { assertKnownFlags, booleanFlag, numberFlag, parseCli, requiredStringFlag, stringListFlag, stringValueFlag, type Flags } from "../args.js";
import { normalizeForkSamplePct, normalizeForkSandboxConcurrency } from "../../agent/collectShared.js";
import { parseModelSpecs } from "../../models/modelRegistry.js";
import { formatErrorForLog, ProgressLogger } from "../../utils/progressLogger.js";
import { parseSandboxProvider } from "../../sandbox/providers.js";
import { setupProgressConfig } from "./flags.js";
import { officialSwebenchTestGrader, pruneSwebenchTaskScratch, swebenchRowForForkTask } from "./task-runner.js";
import { runForkBatch } from "../collect/fork-batch.js";

const COLLECT_SWEBENCH_FORKS_FLAGS = [
  "run-dir",
  "models",
  "instance-id",
  "instances-file",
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
  const parsed = parseCli(["collect-swebench-forks", ...process.argv.slice(2)]);
  assertKnownFlags(parsed.flags, COLLECT_SWEBENCH_FORKS_FLAGS, "collect:swebench-forks");
  const verbose = booleanFlag(parsed.flags, "verbose");
  const logger = new ProgressLogger({
    title: "SWE-bench fork collection",
    stream: process.stderr,
    enabled: !booleanFlag(parsed.flags, "no-progress"),
    verbose,
  });

  try {
    const runDir = resolve(requiredStringFlag(parsed.flags, "run-dir"));
    const models = parseModelSpecs(requiredStringFlag(parsed.flags, "models"));
    if (models.length === 0) throw new Error("--models must list at least one candidate model in weak-to-strong order");
    const forks = await forksFileSelection(parsed.flags);
    const instanceIds = await instanceIdSelection(parsed.flags, forks);
    const sandboxProviderValue = stringValueFlag(parsed.flags, "sandbox-provider");
    const sandboxConcurrency = normalizeForkSandboxConcurrency(numberFlag(parsed.flags, "sandbox-concurrency"));

    const outcome = await runForkBatch({
      runDir,
      models,
      taskIds: instanceIds,
      forkSamplePct: normalizeForkSamplePct(numberFlag(parsed.flags, "fork-sample-pct")),
      sandboxConcurrency,
      rerunCompleted: booleanFlag(parsed.flags, "rerun-completed"),
      forkTurnsByTaskId: forks,
      pruneDebugArtifacts: booleanFlag(parsed.flags, "prune-debug-artifacts"),
      pruneScratchForTask: async (taskId) => await pruneSwebenchTaskScratch(runDir, taskId, "full"),
      gradeTestForTask: async (taskId) => officialSwebenchTestGrader(await swebenchRowForForkTask(runDir, taskId)),
      sandboxProviderOverride: sandboxProviderValue === undefined ? undefined : parseSandboxProvider(sandboxProviderValue),
      setupProgress: setupProgressConfig(),
      logger,
      verbose,
    });
    process.stdout.write(`${JSON.stringify({ kind: "swebench_forks_batch_result", ...outcome }, null, 2)}\n`);
    if (outcome.status !== "completed") process.exitCode = 1;
  } catch (error) {
    logger.error(formatErrorForLog(error, { verbose }));
    process.exitCode = 1;
  } finally {
    logger.close();
  }
}

async function instanceIdSelection(flags: Flags, forks: Map<string, number[]> | undefined): Promise<string[] | undefined> {
  const instanceIds = [...stringListFlag(flags, "instance-id")];
  const instancesFile = stringValueFlag(flags, "instances-file");
  if (instancesFile !== undefined) {
    const lines = (await readFile(instancesFile, "utf8"))
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter((line) => line.length > 0 && !line.startsWith("#"));
    instanceIds.push(...lines);
  }
  if (forks !== undefined) instanceIds.push(...forks.keys());
  const unique = [...new Set(instanceIds)];
  return unique.length === 0 ? undefined : unique;
}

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
    const taskId = parsed.taskId ?? parsed.instanceId;
    const turn = parsed.turn;
    if (typeof taskId !== "string" || typeof turn !== "number" || !Number.isInteger(turn) || turn <= 0) {
      throw new Error(`--forks-file rows must be {"taskId" | "instanceId": string, "turn": positive integer}, got: ${line}`);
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
