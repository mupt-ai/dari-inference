#!/usr/bin/env node
import { existsSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { gunzipSync } from "node:zlib";
import type { Message } from "@earendil-works/pi-ai";
import { assertKnownFlags, numberFlag, parseCli, requiredStringFlag, stringFlag, stringListFlag, type Flags } from "./args.js";
import { isMainModule } from "./main-module.js";
import { buildPolicyRowsForDecision, type RouterPolicyDecision, type RouterPolicyRow } from "../dataset/router_policy_dataset.js";
import { validateEvals, type MetricsPerRowRange } from "../dataset/router_evals.js";
import { OfficialOutcomeReader } from "../dataset/router_outcome_artifacts.js";
import { splitTaskIds, type RouterDatasetContext, type RouterDatasetDecision } from "../dataset/router_sft_dataset.js";
import type { JsonObject } from "../types.js";
import { createRng } from "../utils/random.js";
import { nowIso } from "../utils/time.js";
import { writeJson } from "../storage/jsonl.js";

const FLAGS = [
  "run-dir", "source-run-dir", "models", "evals", "metrics-per-row-min", "metrics-per-row-max", "out-dir",
  "train-subsets-per-decision", "forced-fallback-model", "seed", "val-fraction",
] as const;

interface Options {
  runDir: string;
  sourceRunDir: string;
  models: string[];
  evalsPath: string;
  metricsPerRow: MetricsPerRowRange;
  outDir: string;
  trainSubsetsPerDecision: number;
  forcedFallbackModel?: string;
  seed: number;
  valFraction: number;
}

export async function main(argv: string[]): Promise<void> {
  const { flags } = parseCli(["build-router-policy", ...argv]);
  assertKnownFlags(flags, FLAGS, "build-router-policy");
  const options = resolveOptions(flags);
  const evalMetrics = validateEvals(JSON.parse(readFileSync(options.evalsPath, "utf8")) as JsonObject, options.models);
  if (options.metricsPerRow.max > evalMetrics.length) throw new Error("--metrics-per-row-max exceeds available eval metrics");

  const taskDirs = listTaskResultDirs(options.runDir);
  const sourceDecisions = loadDecisions(options.sourceRunDir);
  const outcomeReader = new OfficialOutcomeReader();
  const valTasks = splitTaskIds(taskDirs.map((item) => item.taskId), options.valFraction, createRng(options.seed + 1));
  const rng = createRng(options.seed);
  const train: RouterPolicyRow[] = [];
  const val: RouterPolicyRow[] = [];
  let seen = 0;
  let dropped = 0;

  for (const { taskId, resultDir } of taskDirs) {
    for (const decision of readJsonl<RouterPolicyDecision>(join(resultDir, "decisions.jsonl"))) {
      seen += 1;
      const sourceDecision = sourceDecisions.get(decision.decisionId);
      const raw = readRawTurnContext(resultDir, decision);
      if (!sourceDecision || !raw) {
        dropped += 1;
        continue;
      }
      const isVal = valTasks.has(taskId);
      const observationsByModelKey = outcomeReader.collect({
        sourceRunDir: options.sourceRunDir,
        sourceDecision,
        ...(decision.verification?.verificationRuns
          ? { verificationRunDirs: decision.verification.verificationRuns }
          : {}),
      });
      const rows = buildPolicyRowsForDecision({
        decision,
        sourceDecision,
        context: raw.context,
        transcriptMessages: raw.messages,
        selectedWorstFirst: options.models,
        observationsByModelKey,
        ...(options.forcedFallbackModel ? { forcedFallbackModel: options.forcedFallbackModel } : {}),
        evalMetrics,
        metricsPerRow: options.metricsPerRow,
        subsetsPerDecision: isVal ? 0 : options.trainSubsetsPerDecision,
        rng,
      });
      if (rows.length === 0) {
        dropped += 1;
        continue;
      }
      (isVal ? val : train).push(...rows);
    }
  }
  if (train.length === 0) {
    throw new Error(`policy export needs a non-empty train split; got ${train.length}/${val.length}`);
  }

  mkdirSync(options.outDir, { recursive: true });
  writeFileSync(join(options.outDir, "train.jsonl"), toJsonl(train), "utf8");
  writeFileSync(join(options.outDir, "val.jsonl"), toJsonl(val), "utf8");
  const fullTrain = train.filter((row) => row.meta.variant === "full");
  const stats = {
    schemaVersion: 1,
    kind: "router_policy_dataset_stats",
    createdAt: nowIso(),
    runDir: options.runDir,
    sourceRunDir: options.sourceRunDir,
    models: options.models,
    seed: options.seed,
    valFraction: options.valFraction,
    trainSubsetsPerDecision: options.trainSubsetsPerDecision,
    ...(options.forcedFallbackModel ? { forcedFallbackModel: options.forcedFallbackModel } : {}),
    tasks: taskDirs.length,
    valTasks: valTasks.size,
    decisionsSeen: seen,
    decisionsDropped: dropped,
    rows: { train: train.length, trainDecisions: fullTrain.length, val: val.length },
    slices: {
      trainHard: fullTrain.filter((row) => row.meta.hard && !row.meta.forced).length,
      valHard: val.filter((row) => row.meta.hard && !row.meta.forced).length,
      trainForced: fullTrain.filter((row) => row.meta.forced).length,
      valForced: val.filter((row) => row.meta.forced).length,
    },
    promptChars: summarizeNumbers([...fullTrain, ...val].map((row) => row.meta.promptChars)),
    repeatedOutcomeDecisions: [...fullTrain, ...val].filter((row) => row.outcomes.some((outcome) => outcome.attempts > 1)).length,
    officialOutcomeArtifacts: outcomeReader.stats,
  };
  await writeJson(join(options.outDir, "stats.json"), stats);
  console.log(`tasks=${taskDirs.length} valTasks=${valTasks.size} decisions=${seen} dropped=${dropped}`);
  console.log(`rows train=${train.length} (${fullTrain.length} decisions) val=${val.length}`);
  console.log(
    `hard train=${stats.slices.trainHard} val=${stats.slices.valHard}; `
    + `forced train=${stats.slices.trainForced} val=${stats.slices.valForced}`,
  );
  console.log(`prompt chars max=${stats.promptChars.max} p95=${stats.promptChars.p95} -> ${options.outDir}`);
}

function resolveOptions(flags: Flags): Options {
  const runDir = requiredStringFlag(flags, "run-dir");
  const models = stringListFlag(flags, "models");
  if (models.length < 2) throw new Error("--models requires at least two weak-to-strong model ids");
  const min = numberFlag(flags, "metrics-per-row-min", 2) as number;
  const max = numberFlag(flags, "metrics-per-row-max", 4) as number;
  const trainSubsetsPerDecision = numberFlag(flags, "train-subsets-per-decision", 3) as number;
  if (!Number.isInteger(min) || !Number.isInteger(max) || min < 1 || max < min) {
    throw new Error("metric counts must be positive integers with min <= max");
  }
  if (!Number.isInteger(trainSubsetsPerDecision) || trainSubsetsPerDecision < 0) {
    throw new Error("--train-subsets-per-decision must be a non-negative integer");
  }
  return {
    runDir,
    sourceRunDir: stringFlag(flags, "source-run-dir") ?? runDir,
    models,
    evalsPath: requiredStringFlag(flags, "evals"),
    metricsPerRow: { min, max },
    outDir: stringFlag(flags, "out-dir") ?? join(runDir, "router-policy"),
    trainSubsetsPerDecision,
    ...(stringFlag(flags, "forced-fallback-model")
      ? { forcedFallbackModel: stringFlag(flags, "forced-fallback-model") as string }
      : {}),
    seed: numberFlag(flags, "seed", 7) as number,
    valFraction: numberFlag(flags, "val-fraction", 0.1) as number,
  };
}

function listTaskResultDirs(runDir: string): Array<{ taskId: string; resultDir: string }> {
  const tasksDir = join(runDir, "tasks");
  if (!existsSync(tasksDir)) throw new Error(`No tasks directory under ${runDir}`);
  return readdirSync(tasksDir).sort().flatMap((taskId) => {
    const resultDir = join(tasksDir, taskId, "result");
    return existsSync(join(resultDir, "decisions.jsonl")) ? [{ taskId, resultDir }] : [];
  });
}

function loadDecisions(runDir: string): Map<string, RouterDatasetDecision> {
  const decisions = new Map<string, RouterDatasetDecision>();
  for (const { resultDir } of listTaskResultDirs(runDir)) {
    for (const decision of readJsonl<RouterDatasetDecision>(join(resultDir, "decisions.jsonl"))) {
      decisions.set(decision.decisionId, decision);
    }
  }
  return decisions;
}

function readRawTurnContext(
  resultDir: string,
  decision: RouterDatasetDecision,
): { context: RouterDatasetContext; messages: Message[] } | undefined {
  const path = join(resultDir, decision.contextPath);
  if (!existsSync(path)) return undefined;
  try {
    const parsed = JSON.parse(gunzipSync(readFileSync(path)).toString("utf8")) as {
      kind?: string; systemPrompt?: string; availableTools?: Array<{ name: string; description?: string }>; messages?: Message[];
    };
    if (
      parsed.kind !== "sandbox_turn_raw_context"
      || typeof parsed.systemPrompt !== "string"
      || !Array.isArray(parsed.messages)
    ) return undefined;
    return {
      context: { systemPrompt: parsed.systemPrompt, availableTools: parsed.availableTools ?? [] },
      messages: parsed.messages,
    };
  } catch {
    return undefined;
  }
}

function readJsonl<T>(path: string): T[] {
  return readFileSync(path, "utf8").split("\n").filter((line) => line.trim()).map((line) => JSON.parse(line) as T);
}

function toJsonl(rows: readonly RouterPolicyRow[]): string {
  return rows.map((row) => JSON.stringify(row)).join("\n") + "\n";
}

function summarizeNumbers(values: number[]): { min: number; p50: number; p95: number; max: number } {
  const sorted = [...values].sort((a, b) => a - b);
  const at = (fraction: number) => sorted[Math.min(sorted.length - 1, Math.floor(fraction * sorted.length))] ?? 0;
  return { min: sorted[0] ?? 0, p50: at(0.5), p95: at(0.95), max: sorted.at(-1) ?? 0 };
}

if (isMainModule(import.meta.url)) {
  main(process.argv.slice(2)).catch((error: unknown) => {
    console.error(error instanceof Error ? error.message : String(error));
    process.exit(1);
  });
}
