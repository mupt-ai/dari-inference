#!/usr/bin/env node
// Builds router SFT train/val JSONL from a baseline/fork run's per-task
// result/decisions.jsonl and the raw turn context artifacts they reference
// (result/contexts/baseline/turn-NNN.json.gz). Successor to the deleted
// normalized-run builder; consumes the compact result contract directly.
import { existsSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { gunzipSync } from "node:zlib";
import { isMainModule } from "./main-module.js";
import { assertKnownFlags, numberFlag, parseCli, requiredStringFlag, stringFlag, stringListFlag, type Flags } from "./args.js";
import { writeJson } from "../storage/jsonl.js";
import { nowIso } from "../utils/time.js";
import { createRng } from "../utils/random.js";
import type { JsonObject } from "../types.js";
import { validateEvals, type MetricsPerRowRange } from "../dataset/router_evals.js";
import type { Message } from "@earendil-works/pi-ai";
import {
  buildRowsForDecision,
  splitTaskIds,
  type RouterDatasetContext,
  type RouterDatasetDecision,
  type SftChatRow,
} from "../dataset/router_sft_dataset.js";

const BUILD_ROUTER_SFT_FLAGS = [
  "run-dir",
  "models",
  "evals",
  "metrics-per-row-min",
  "metrics-per-row-max",
  "out-dir",
  "subsets-per-fork",
  "seed",
  "val-fraction",
  "hard-oversample",
  "max-prompt-chars",
] as const;

export async function main(argv: string[]): Promise<void> {
  const { flags } = parseCli(["build-router-sft", ...argv]);
  assertKnownFlags(flags, BUILD_ROUTER_SFT_FLAGS, "build-router-sft");
  const options = resolveOptions(flags);

  const evalsRaw = JSON.parse(readFileSync(options.evalsPath, "utf8")) as JsonObject;
  const evalMetrics = validateEvals(evalsRaw, options.models);
  if (options.metricsPerRow.max > evalMetrics.length) {
    throw new Error(`--metrics-per-row-max ${options.metricsPerRow.max} exceeds the ${evalMetrics.length} metrics in ${options.evalsPath}`);
  }

  const taskDirs = listTaskResultDirs(options.runDir);
  if (taskDirs.length === 0) throw new Error(`No tasks/*/result/decisions.jsonl under ${options.runDir}`);

  const rng = createRng(options.seed);
  const valTaskIds = splitTaskIds(taskDirs.map((dir) => dir.taskId), options.valFraction, createRng(options.seed + 1));

  const trainRows: SftChatRow[] = [];
  const trainOversampledRows: SftChatRow[] = [];
  const trainBuilders: Array<() => SftChatRow[]> = [];
  const valRows: SftChatRow[] = [];
  let decisionsSeen = 0;
  let decisionsDropped = 0;

  for (const { taskId, resultDir } of taskDirs) {
    for (const decision of readJsonl<RouterDatasetDecision>(join(resultDir, "decisions.jsonl"))) {
      decisionsSeen += 1;
      const raw = readRawTurnContext(resultDir, decision);
      if (raw === undefined) {
        decisionsDropped += 1;
        continue;
      }
      const buildRows = (): SftChatRow[] =>
        buildRowsForDecision({
          decision,
          context: raw.context,
          transcriptMessages: raw.messages,
          selectedWorstFirst: options.models,
          evalMetrics,
          metricsPerRow: options.metricsPerRow,
          subsetsPerFork: options.subsetsPerFork,
          rng,
          maxPromptChars: options.maxPromptChars,
        });
      const rows = buildRows();
      if (rows.length === 0) {
        decisionsDropped += 1;
        continue;
      }
      const isVal = valTaskIds.has(taskId);
      (isVal ? valRows : trainRows).push(...rows);
      // Every exported train decision joins the balancing pool: subset
      // variants are drawn per render, so a decision whose first draw came
      // out all-easy can still emit hard rows on later draws.
      if (!isVal) trainBuilders.push(buildRows);
    }
  }

  // Run-1 collapsed to always-weakest because ~90% of labels were the
  // weakest offered config, and the flat-oversampled follow-up still
  // under-shot the rung: it escalated but picked mid-tier labels because
  // top-rung hard labels are the rarest. Oversampling therefore re-renders
  // hard decisions (fresh offered-subset, metric, and jitter draws — distinct
  // prompts, not verbatim duplicates) until every hard label class reaches
  // the same target count: hardOversample times the largest class. Val stays
  // untouched so metrics remain honest.
  const hardTrain = trainRows.filter(isHardRow);
  const hardOversampleShortfall: Record<string, number> = {};
  if (options.hardOversample > 1 && hardTrain.length > 0) {
    const produced = labelHistogram(hardTrain);
    const target = options.hardOversample * Math.max(...Object.values(produced));
    const maxPasses = 4 * options.hardOversample * Object.keys(produced).length;
    let emptyPasses = 0;
    for (let pass = 0; pass < maxPasses && Object.values(produced).some((count) => count < target); pass += 1) {
      let added = 0;
      for (const buildRows of trainBuilders) {
        for (const row of buildRows().filter(isHardRow)) {
          if ((produced[row.meta.label] ?? 0) >= target) continue;
          produced[row.meta.label] = (produced[row.meta.label] ?? 0) + 1;
          trainOversampledRows.push(row);
          added += 1;
        }
      }
      // A single empty pass can be RNG bad luck: an under-target label may
      // only appear under specific offered-subset draws. Only repeated empty
      // passes indicate the remaining classes can no longer be produced.
      emptyPasses = added === 0 ? emptyPasses + 1 : 0;
      if (emptyPasses >= 5) break;
    }
    // The pass caps are heuristics, so balancing can legitimately stop
    // short (a rare label may be unproducible from the surviving hard
    // decisions); record and report the shortfall instead of implying the
    // classes are balanced.
    for (const [label, count] of Object.entries(produced)) {
      if (count < target) hardOversampleShortfall[label] = target - count;
    }
    for (const [label, missing] of Object.entries(hardOversampleShortfall)) {
      console.error(`warning: hard label ${label} ended ${missing} rows below the ${target}-row balance target`);
    }
  }
  const outTrainRows = [...trainRows, ...trainOversampledRows];
  if (outTrainRows.length === 0) {
    throw new Error(
      valRows.length === 0
        ? `Export produced no rows: all ${decisionsSeen} decisions were dropped (${decisionsDropped} unusable labels, pruned contexts, or no passing model in --models)`
        : `Every exported row landed in val (${valRows.length} rows); a ${taskDirs.length}-task run cannot support --val-fraction ${options.valFraction}`,
    );
  }

  mkdirSync(options.outDir, { recursive: true });
  writeFileSync(join(options.outDir, "train.jsonl"), toJsonl(outTrainRows), "utf8");
  writeFileSync(join(options.outDir, "val.jsonl"), toJsonl(valRows), "utf8");

  const stats = {
    schemaVersion: 1,
    kind: "router_sft_dataset_stats",
    createdAt: nowIso(),
    runDir: options.runDir,
    models: options.models,
    evalMetrics: evalMetrics.map((metric) => metric.key),
    metricsPerRow: options.metricsPerRow,
    seed: options.seed,
    subsetsPerFork: options.subsetsPerFork,
    valFraction: options.valFraction,
    hardOversample: options.hardOversample,
    tasks: taskDirs.length,
    valTasks: valTaskIds.size,
    decisionsSeen,
    decisionsDropped,
    rows: { train: outTrainRows.length, trainUnique: trainRows.length, val: valRows.length },
    hardRows: { train: hardTrain.length, val: valRows.filter(isHardRow).length },
    hardOversampleShortfall,
    labelHistogram: { train: labelHistogram(outTrainRows), val: labelHistogram(valRows) },
  };
  await writeJson(join(options.outDir, "stats.json"), stats);

  console.log(`tasks=${taskDirs.length} (val=${valTaskIds.size}) decisions=${decisionsSeen} dropped=${decisionsDropped}`);
  console.log(
    `rows: train=${outTrainRows.length} (unique=${trainRows.length}, hard=${hardTrain.length} x${options.hardOversample}) val=${valRows.length} (hard=${stats.hardRows.val}) -> ${options.outDir}`,
  );
  console.log("train label histogram:");
  for (const [label, count] of Object.entries(labelHistogram(outTrainRows)).sort((a, b) => b[1] - a[1])) {
    console.log(`  ${String(count).padStart(6)} ${label}`);
  }
}

// A row is hard when the correct answer is not simply the weakest offered
// model — exactly the slice the trivial always-weakest policy gets wrong.
function isHardRow(row: SftChatRow): boolean {
  return row.meta.label !== row.meta.offeredModels[0];
}

interface RawTurnContext {
  context: RouterDatasetContext;
  messages: Message[];
}

// Decision rows always reference the canonical baseline context artifact;
// a missing or foreign-kind file means the run dir was pruned or corrupted,
// and the decision is dropped rather than exported with a wrong transcript.
function readRawTurnContext(resultDir: string, decision: RouterDatasetDecision): RawTurnContext | undefined {
  const contextPath = join(resultDir, decision.contextPath);
  if (!existsSync(contextPath)) return undefined;
  let parsed: {
    kind?: string;
    systemPrompt?: string;
    availableTools?: Array<{ name: string; description?: string }>;
    messages?: Message[];
  };
  try {
    parsed = JSON.parse(gunzipSync(readFileSync(contextPath)).toString("utf8")) as typeof parsed;
  } catch {
    // Truncated gzip or invalid JSON is the same condition as a pruned
    // artifact: drop the decision instead of aborting the export.
    return undefined;
  }
  if (parsed.kind !== "sandbox_turn_raw_context") return undefined;
  if (typeof parsed.systemPrompt !== "string" || !Array.isArray(parsed.messages)) return undefined;
  return {
    context: { systemPrompt: parsed.systemPrompt, availableTools: parsed.availableTools ?? [] },
    messages: parsed.messages,
  };
}

interface ResolvedOptions {
  runDir: string;
  models: string[];
  evalsPath: string;
  metricsPerRow: MetricsPerRowRange;
  outDir: string;
  subsetsPerFork: number;
  seed: number;
  valFraction: number;
  hardOversample: number;
  maxPromptChars: number;
}

function resolveOptions(flags: Flags): ResolvedOptions {
  const runDir = requiredStringFlag(flags, "run-dir");
  const models = stringListFlag(flags, "models");
  if (models.length < 2) throw new Error("--models requires at least two provider/model:thinkingLevel entries, ordered worst to best");
  const metricsPerRowMin = numberFlag(flags, "metrics-per-row-min", 2) as number;
  const metricsPerRowMax = numberFlag(flags, "metrics-per-row-max", 4) as number;
  if (!Number.isInteger(metricsPerRowMin) || metricsPerRowMin < 1 || !Number.isInteger(metricsPerRowMax) || metricsPerRowMax < metricsPerRowMin) {
    throw new Error("--metrics-per-row-min/--metrics-per-row-max must be positive integers with min <= max");
  }
  const hardOversample = numberFlag(flags, "hard-oversample", 1) as number;
  if (!Number.isInteger(hardOversample) || hardOversample < 1) throw new Error("--hard-oversample must be a positive integer");
  return {
    runDir,
    models,
    evalsPath: requiredStringFlag(flags, "evals"),
    metricsPerRow: { min: metricsPerRowMin, max: metricsPerRowMax },
    outDir: stringFlag(flags, "out-dir") ?? join(runDir, "router-sft"),
    subsetsPerFork: numberFlag(flags, "subsets-per-fork", 3) as number,
    seed: numberFlag(flags, "seed", 7) as number,
    valFraction: numberFlag(flags, "val-fraction", 0.1) as number,
    hardOversample,
    // Caps the entire user prompt (model list, evals, agent system prompt,
    // tools, transcript). Messages are never clipped individually; over-budget
    // transcripts drop whole messages oldest-first. Code and tool logs
    // tokenize near 2.5-3 chars/token, so 88k chars targets a 32k-token
    // training window with room for the chat template and completion.
    maxPromptChars: numberFlag(flags, "max-prompt-chars", 88000) as number,
  };
}

function listTaskResultDirs(runDir: string): Array<{ taskId: string; resultDir: string }> {
  const tasksDir = join(runDir, "tasks");
  if (!existsSync(tasksDir)) throw new Error(`No tasks directory under ${runDir}`);
  const result: Array<{ taskId: string; resultDir: string }> = [];
  for (const taskId of readdirSync(tasksDir).sort()) {
    const resultDir = join(tasksDir, taskId, "result");
    if (existsSync(join(resultDir, "decisions.jsonl"))) result.push({ taskId, resultDir });
  }
  return result;
}

function readJsonl<T>(path: string): T[] {
  return readFileSync(path, "utf8")
    .split("\n")
    .filter((line) => line.trim().length > 0)
    .map((line) => JSON.parse(line) as T);
}

function toJsonl(rows: readonly SftChatRow[]): string {
  return rows.map((row) => JSON.stringify(row)).join("\n") + (rows.length > 0 ? "\n" : "");
}

function labelHistogram(rows: readonly SftChatRow[]): Record<string, number> {
  const histogram: Record<string, number> = {};
  for (const row of rows) histogram[row.meta.label] = (histogram[row.meta.label] ?? 0) + 1;
  return histogram;
}

if (isMainModule(import.meta.url)) {
  main(process.argv.slice(2)).catch((error: unknown) => {
    console.error(error instanceof Error ? error.message : String(error));
    process.exit(1);
  });
}
