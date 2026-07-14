#!/usr/bin/env node
import { existsSync, realpathSync, statfsSync, statSync } from "node:fs";
import { mkdir, readFile, readdir, rename, rm, writeFile } from "node:fs/promises";
import { basename, dirname, join, resolve } from "node:path";
import { normalizeForkSandboxConcurrency } from "../agent/collectShared.js";
import { modelConfigId, modelMatchKey, type RouterDatasetDecision } from "../dataset/router_sft_dataset.js";
import { parseModelSpecs } from "../models/modelRegistry.js";
import type { ModelRef } from "../types.js";
import { runCommand } from "../utils/process.js";
import { ProgressLogger } from "../utils/progressLogger.js";
import { nowIso } from "../utils/time.js";
import {
  FORKS_MANIFEST_FILE,
  FORKS_STATUS_FILE,
  FORKS_SUMMARY_FILE,
  runForkBatch,
} from "./collect/fork-batch.js";
import { assertKnownFlags, booleanFlag, numberFlag, parseCli, requiredStringFlag, stringFlag } from "./args.js";
import { isMainModule } from "./main-module.js";
import { setupProgressConfig } from "./swebench/flags.js";
import { officialSwebenchTestGrader, swebenchRowForForkTask } from "./swebench/task-runner.js";

const DEFAULT_MODELS = [
  "fireworks/deepseek-v4-flash:high",
  "fireworks/deepseek-v4-pro:high",
  "fireworks/glm-5p2:high",
  "openai/gpt-5.5:high",
].join(",");

const FLAGS = [
  "source-run-dir",
  "reports-dir",
  "verification-run-prefix",
  "verified-run-dir",
  "sample-count",
  "models",
  "sandbox-concurrency",
  "max-verification-forks",
  "min-free-gib",
  "execute",
  "force-rerun",
  "no-progress",
  "verbose",
] as const;

interface VerificationOptions {
  sourceRunDir: string;
  reportsDir: string;
  verificationRunPrefix: string;
  verifiedRunDir: string;
  sampleCount: number;
  models: string;
  sandboxConcurrency: number;
  maxVerificationForks: number;
  minFreeGiB: number;
  execute: boolean;
  forceRerun: boolean;
  progress: boolean;
  verbose: boolean;
}

export interface SelectedVerificationDecision {
  taskId: string;
  turn: number;
  decisionId: string;
  label: string;
  firstCandidate: string;
  candidateCount: number;
  passingModels: string[];
}

export interface SelectionSummary {
  sourceRunDir: string;
  totalDecisions: number;
  usableDecisions: number;
  allFailedDecisions: number;
  incompleteDecisions: number;
  hardDecisions: number;
  taskCount: number;
  plannedForksPerSample: number;
  labelHistogram: Record<string, number>;
  taskHistogram: Record<string, number>;
}

export interface SelectionResult {
  rows: SelectedVerificationDecision[];
  summary: SelectionSummary;
}

interface VerificationMetadata {
  schemaVersion: 1;
  method: "all_verification_runs_must_pass";
  sourceDecisionId: string;
  sourceLabel: string | null;
  verificationRuns: string[];
  perRunLabelStatus: string[];
  perRunPassingModels: string[][];
}

interface VerifiedDecision extends RouterDatasetDecision {
  label: RouterDatasetDecision["label"] & { preferenceRule: string };
  verification: VerificationMetadata;
}

export interface MergeSummary {
  sourceRun: string;
  outRun: string;
  forksFile: string;
  verificationRuns: string[];
  selectedDecisions: number;
  rewrittenFiles: number;
  rewrittenRows: number;
  changedLabels: number;
  sourceLabelHistogram: Record<string, number>;
  verifiedLabelHistogram: Record<string, number>;
  decisions: Array<{
    decisionId: string;
    taskId: string;
    turn: number;
    sourceLabel: string | null;
    verifiedLabel: string;
    changed: boolean;
    perRunLabelStatus: string[];
    perRunPassingModels: string[][];
  }>;
}

export async function main(argv: string[]): Promise<void> {
  const { flags } = parseCli(["verify-router-decisions", ...argv]);
  assertKnownFlags(flags, FLAGS, "verify:router-decisions");
  const options = resolveOptions(flags);
  const selection = await selectHardDecisions(options.sourceRunDir);
  if (selection.rows.length === 0) {
    throw new Error(`no hard decisions found in ${options.sourceRunDir}`);
  }
  const forksFile = join(options.reportsDir, "hard-forks.jsonl");
  await writeSelectionReports(selection, forksFile, options.reportsDir);

  const totalPlanned = selection.summary.plannedForksPerSample * options.sampleCount;
  if (totalPlanned > options.maxVerificationForks) {
    throw new Error(
      `planned verification forks ${totalPlanned} exceeds --max-verification-forks ${options.maxVerificationForks}`,
    );
  }
  const verificationRunDirs = Array.from(
    { length: options.sampleCount },
    (_, index) => `${options.verificationRunPrefix}${index + 1}`,
  );
  const plan = {
    kind: "router_verification_plan",
    sourceRunDir: options.sourceRunDir,
    forksFile,
    selectedDecisions: selection.rows.length,
    plannedForksPerSample: selection.summary.plannedForksPerSample,
    totalPlannedForks: totalPlanned,
    verificationRunDirs,
    verifiedRunDir: options.verifiedRunDir,
    models: options.models,
    sandboxConcurrency: options.sandboxConcurrency,
    execute: options.execute,
  };
  await writeJson(join(options.reportsDir, "verification-plan.json"), plan);
  process.stdout.write(`${JSON.stringify(plan, null, 2)}\n`);
  if (!options.execute) {
    process.stdout.write("Plan written. Re-run with --execute to clone runs, launch verification, and merge labels.\n");
    return;
  }

  for (const [index, runDir] of verificationRunDirs.entries()) {
    await runVerificationSample({
      options,
      sampleId: `r${index + 1}`,
      runDir,
      forksFile,
      selection: selection.rows,
    });
  }
  await cloneRunDir(
    options.sourceRunDir,
    options.verifiedRunDir,
    options.minFreeGiB,
    options.forceRerun,
  );
  const mergeSummary = await mergeVerifiedDecisions({
    sourceRunDir: options.sourceRunDir,
    outRunDir: options.verifiedRunDir,
    forksFile,
    verificationRunDirs,
  });
  await writeMergeReports(mergeSummary, options.reportsDir);
  process.stdout.write(
    `Verification complete: ${mergeSummary.selectedDecisions} decisions, `
    + `${mergeSummary.changedLabels} labels changed -> ${options.verifiedRunDir}\n`,
  );
}

export async function selectHardDecisions(sourceRunDir: string): Promise<SelectionResult> {
  const taskOrder = await loadTaskOrder(sourceRunDir);
  const rows: SelectedVerificationDecision[] = [];
  let totalDecisions = 0;
  let usableDecisions = 0;
  let allFailedDecisions = 0;
  let incompleteDecisions = 0;
  const labelHistogram = new Map<string, number>();
  const taskHistogram = new Map<string, number>();

  for (const path of await decisionFiles(sourceRunDir)) {
    for (const decision of await readJsonl<RouterDatasetDecision>(path)) {
      totalDecisions += 1;
      if (decision.label.labelStatus === "all_failed") {
        allFailedDecisions += 1;
        continue;
      }
      if (decision.label.labelStatus !== "usable") {
        incompleteDecisions += 1;
        continue;
      }
      usableDecisions += 1;
      const candidates = decision.candidates.map((candidate) => candidate.model);
      const passing = new Set((decision.label.passingModels ?? []).map(modelMatchKey));
      const weakestPassing = candidates.find((candidate) => passing.has(modelMatchKey(candidate)));
      const firstCandidate = candidates[0];
      if (!weakestPassing || !firstCandidate || modelMatchKey(weakestPassing) === modelMatchKey(firstCandidate)) {
        continue;
      }
      const candidateIds = candidates.map(modelConfigId);
      const label = modelConfigId(weakestPassing);
      const firstCandidateId = modelConfigId(firstCandidate);
      increment(labelHistogram, label);
      increment(taskHistogram, decision.taskId);
      rows.push({
        taskId: decision.taskId,
        turn: decision.turn,
        decisionId: decision.decisionId,
        label,
        firstCandidate: firstCandidateId,
        candidateCount: candidateIds.length,
        passingModels: candidates.filter((candidate) => passing.has(modelMatchKey(candidate))).map(modelConfigId),
      });
    }
  }
  rows.sort((left, right) => {
    const taskDelta = (taskOrder.get(left.taskId) ?? Number.MAX_SAFE_INTEGER)
      - (taskOrder.get(right.taskId) ?? Number.MAX_SAFE_INTEGER);
    return taskDelta || left.taskId.localeCompare(right.taskId) || left.turn - right.turn;
  });
  return {
    rows,
    summary: {
      sourceRunDir,
      totalDecisions,
      usableDecisions,
      allFailedDecisions,
      incompleteDecisions,
      hardDecisions: rows.length,
      taskCount: taskHistogram.size,
      plannedForksPerSample: rows.reduce((sum, row) => sum + Math.max(0, row.candidateCount - 1), 0),
      labelHistogram: Object.fromEntries(labelHistogram),
      taskHistogram: Object.fromEntries(taskHistogram),
    },
  };
}

export async function mergeVerifiedDecisions(options: {
  sourceRunDir: string;
  outRunDir: string;
  forksFile: string;
  verificationRunDirs: string[];
}): Promise<MergeSummary> {
  const sourceRun = realpathSync(options.sourceRunDir);
  const outRun = realpathSync(options.outRunDir);
  if (sourceRun === outRun) throw new Error("refusing to rewrite the source run; verified output must be a copy");
  if (options.verificationRunDirs.length === 0) throw new Error("at least one verification run is required");

  const selectedIds = (await readJsonl<{ decisionId?: unknown }>(options.forksFile)).map((row) => {
    if (typeof row.decisionId !== "string") throw new Error("fork selection row has no decisionId");
    return row.decisionId;
  });
  if (new Set(selectedIds).size !== selectedIds.length) throw new Error("fork selection contains duplicate decision IDs");
  const sourceDecisions = await loadDecisions(sourceRun);
  const verificationDecisions = await Promise.all(options.verificationRunDirs.map(loadDecisions));
  const replacements = new Map<string, VerifiedDecision>();
  const sourceLabelHistogram = new Map<string, number>();
  const verifiedLabelHistogram = new Map<string, number>();
  const decisions: MergeSummary["decisions"] = [];
  let changedLabels = 0;

  for (const decisionId of selectedIds) {
    const original = sourceDecisions.get(decisionId);
    if (!original) throw new Error(`selected decision missing from source run: ${decisionId}`);
    const candidates = original.candidates.map((candidate) => candidate.model);
    const candidateKeys = candidates.map(modelMatchKey);
    const sourceLabel = preferredLabel(original);
    if (sourceLabel) increment(sourceLabelHistogram, sourceLabel);

    const perRunLabelStatus: string[] = [];
    const perRunPassingModels: string[][] = [];
    const strictPassing = new Set(candidateKeys);
    for (let index = 0; index < verificationDecisions.length; index += 1) {
      const verified = verificationDecisions[index]?.get(decisionId);
      if (!verified) throw new Error(`decision ${decisionId} missing from ${options.verificationRunDirs[index]}`);
      if (!["usable", "all_failed"].includes(verified.label.labelStatus)) {
        throw new Error(
          `decision ${decisionId} is ${verified.label.labelStatus} in ${options.verificationRunDirs[index]}; `
          + "verification runs must be complete before merging",
        );
      }
      perRunLabelStatus.push(verified.label.labelStatus);
      const passKeys = new Set((verified.label.passingModels ?? []).map(modelMatchKey));
      for (const key of strictPassing) if (!passKeys.has(key)) strictPassing.delete(key);
      perRunPassingModels.push(candidates.filter((candidate) => passKeys.has(modelMatchKey(candidate))).map(modelConfigId));
    }

    const passingModels = candidates.filter((candidate) => strictPassing.has(modelMatchKey(candidate)));
    const failingModels = candidates.filter((candidate) => !strictPassing.has(modelMatchKey(candidate)));
    const preferredModel = passingModels[0];
    const verifiedLabel = preferredModel ? modelConfigId(preferredModel) : "<all_failed>";
    const label = preferredModel
      ? {
          labelStatus: "usable",
          passingModels: passingModels.map(cloneModelRef),
          failingModels: failingModels.map(cloneModelRef),
          preferredModel: cloneModelRef(preferredModel),
          preferenceRule: `verified_all_pass_${options.verificationRunDirs.length}x_first_passing_model_order`,
        }
      : {
          labelStatus: "all_failed",
          passingModels: [],
          failingModels: failingModels.map(cloneModelRef),
          preferenceRule: `verified_all_pass_${options.verificationRunDirs.length}x_no_candidate_passed`,
        };
    increment(verifiedLabelHistogram, verifiedLabel);
    const changed = sourceLabel !== verifiedLabel;
    changedLabels += Number(changed);
    const verification: VerificationMetadata = {
      schemaVersion: 1,
      method: "all_verification_runs_must_pass",
      sourceDecisionId: decisionId,
      sourceLabel,
      verificationRuns: options.verificationRunDirs.map((runDir) => resolve(runDir)),
      perRunLabelStatus,
      perRunPassingModels,
    };
    replacements.set(decisionId, { ...original, label, verification });
    decisions.push({
      decisionId,
      taskId: original.taskId,
      turn: original.turn,
      sourceLabel,
      verifiedLabel,
      changed,
      perRunLabelStatus,
      perRunPassingModels,
    });
  }

  let rewrittenFiles = 0;
  let rewrittenRows = 0;
  for (const path of await decisionFiles(outRun)) {
    const rows = await readJsonl<RouterDatasetDecision>(path);
    let touched = false;
    const updated = rows.map((row) => {
      const replacement = replacements.get(row.decisionId);
      if (!replacement) return row;
      touched = true;
      rewrittenRows += 1;
      return replacement;
    });
    if (touched) {
      await writeJsonl(path, updated);
      rewrittenFiles += 1;
    }
  }
  if (rewrittenRows !== selectedIds.length) {
    throw new Error(`rewrote ${rewrittenRows}/${selectedIds.length} selected decisions in verified output`);
  }
  return {
    sourceRun,
    outRun,
    forksFile: resolve(options.forksFile),
    verificationRuns: options.verificationRunDirs.map((runDir) => resolve(runDir)),
    selectedDecisions: selectedIds.length,
    rewrittenFiles,
    rewrittenRows,
    changedLabels,
    sourceLabelHistogram: Object.fromEntries(sourceLabelHistogram),
    verifiedLabelHistogram: Object.fromEntries(verifiedLabelHistogram),
    decisions,
  };
}

export async function cloneRunDir(
  sourceRunDir: string,
  destinationRunDir: string,
  minFreeGiB: number,
  replaceExisting = false,
): Promise<void> {
  const source = realpathSync(sourceRunDir);
  const destination = resolve(destinationRunDir);
  if (source === destination) throw new Error("refusing to clone a run directory onto itself");
  if (!existsSync(join(source, "batch.json")) || !existsSync(join(source, "tasks"))) {
    throw new Error(`source does not look like a router-lab run directory: ${source}`);
  }
  if (existsSync(destination)) {
    if (!existsSync(join(destination, "batch.json")) || !existsSync(join(destination, "tasks"))) {
      throw new Error(`existing destination is not a router-lab run directory: ${destination}`);
    }
    if (!replaceExisting) return;
    await rm(destination, { recursive: true });
  }
  const fileSystem = statfsSync(source);
  const availableGiB = Math.floor((fileSystem.bavail * fileSystem.bsize) / 1024 ** 3);
  if (availableGiB < minFreeGiB) {
    throw new Error(`refusing APFS clone with ${availableGiB} GiB free; require ${minFreeGiB} GiB`);
  }
  await mkdir(dirname(destination), { recursive: true });
  const partial = `${destination}.partial-${process.pid}`;
  await rm(partial, { recursive: true, force: true });
  try {
    await runCommand("/bin/cp", ["-cR", source, partial]);
    await rename(partial, destination);
  } catch (error) {
    await rm(partial, { recursive: true, force: true });
    throw error;
  }
  const sourceInode = statSync(join(source, "batch.json")).ino;
  const destinationInode = statSync(join(destination, "batch.json")).ino;
  if (sourceInode === destinationInode) {
    await rm(destination, { recursive: true, force: true });
    throw new Error("APFS clone produced a hardlink; destination removed");
  }
}

async function runVerificationSample(options: {
  options: VerificationOptions;
  sampleId: string;
  runDir: string;
  forksFile: string;
  selection: SelectedVerificationDecision[];
}): Promise<void> {
  const marker = join(options.runDir, `.router-verification-${options.sampleId}.done.json`);
  if (existsSync(marker) && !options.options.forceRerun) {
    process.stdout.write(`Verification ${options.sampleId} already complete: ${marker}\n`);
    return;
  }
  await cloneRunDir(
    options.options.sourceRunDir,
    options.runDir,
    options.options.minFreeGiB,
    options.options.forceRerun,
  );
  if (realpathSync(options.runDir) === realpathSync(options.options.sourceRunDir)) {
    throw new Error("refusing to run verification against the source run directory");
  }
  await Promise.all([
    rm(join(options.runDir, FORKS_MANIFEST_FILE), { force: true }),
    rm(join(options.runDir, FORKS_STATUS_FILE), { force: true }),
    rm(join(options.runDir, FORKS_SUMMARY_FILE), { force: true }),
    rm(marker, { force: true }),
  ]);

  const forkTurnsByTaskId = new Map<string, number[]>();
  for (const row of options.selection) {
    const turns = forkTurnsByTaskId.get(row.taskId) ?? [];
    turns.push(row.turn);
    forkTurnsByTaskId.set(row.taskId, turns);
  }
  const logger = new ProgressLogger({
    title: `Router verification ${options.sampleId}`,
    stream: process.stderr,
    enabled: options.options.progress,
    verbose: options.options.verbose,
  });
  try {
    const outcome = await runForkBatch({
      runDir: options.runDir,
      models: parseModelSpecs(options.options.models),
      taskIds: [...forkTurnsByTaskId.keys()],
      forkSamplePct: 100,
      sandboxConcurrency: options.options.sandboxConcurrency,
      rerunCompleted: true,
      forkTurnsByTaskId,
      pruneDebugArtifacts: false,
      gradeTestForTask: async (taskId) => officialSwebenchTestGrader(
        await swebenchRowForForkTask(options.runDir, taskId),
      ),
      sandboxProviderOverride: "modal",
      setupProgress: setupProgressConfig(),
      logger,
      verbose: options.options.verbose,
    });
    if (outcome.status !== "completed") throw new Error(`verification ${options.sampleId} failed`);
    await writeJson(marker, {
      schemaVersion: 1,
      kind: "router_verification_sample_complete",
      sampleId: options.sampleId,
      runDir: resolve(options.runDir),
      sourceRunDir: options.options.sourceRunDir,
      forksFile: resolve(options.forksFile),
      sandboxConcurrency: options.options.sandboxConcurrency,
      completedAt: nowIso(),
      outcome,
    });
  } finally {
    logger.close();
  }
}

function resolveOptions(flags: Record<string, string | boolean | string[]>): VerificationOptions {
  const sourceRunDir = realpathSync(requiredStringFlag(flags, "source-run-dir"));
  const sampleCount = positiveIntegerFlag(flags, "sample-count", 2);
  const reportsDir = resolve(stringFlag(flags, "reports-dir") ?? join(sourceRunDir, "router-verification"));
  const verificationRunPrefix = resolve(
    stringFlag(flags, "verification-run-prefix") ?? `${sourceRunDir}-verify-r`,
  );
  const verifiedRunDir = resolve(
    stringFlag(flags, "verified-run-dir") ?? `${sourceRunDir}-verified-labels-r${sampleCount}`,
  );
  const models = stringFlag(flags, "models") ?? DEFAULT_MODELS;
  if (parseModelSpecs(models).length === 0) throw new Error("--models must contain at least one model");
  return {
    sourceRunDir,
    reportsDir,
    verificationRunPrefix,
    verifiedRunDir,
    sampleCount,
    models,
    sandboxConcurrency: normalizeForkSandboxConcurrency(numberFlag(flags, "sandbox-concurrency", 6)),
    maxVerificationForks: positiveIntegerFlag(flags, "max-verification-forks", 900),
    minFreeGiB: nonNegativeIntegerFlag(flags, "min-free-gib", 120),
    execute: booleanFlag(flags, "execute"),
    forceRerun: booleanFlag(flags, "force-rerun"),
    progress: !booleanFlag(flags, "no-progress"),
    verbose: booleanFlag(flags, "verbose"),
  };
}

async function writeSelectionReports(
  selection: SelectionResult,
  forksFile: string,
  reportsDir: string,
): Promise<void> {
  await mkdir(reportsDir, { recursive: true });
  await writeJsonl(forksFile, selection.rows);
  await writeJson(join(reportsDir, "hard-forks.summary.json"), { ...selection.summary, forksFile });
  const labels = Object.entries(selection.summary.labelHistogram)
    .sort((left, right) => right[1] - left[1])
    .map(([label, count]) => `| \`${label}\` | ${count} |`);
  const markdown = [
    "# Hard Verification Fork Selection",
    "",
    "| metric | value |",
    "| --- | ---: |",
    `| total decisions | ${selection.summary.totalDecisions} |`,
    `| usable decisions | ${selection.summary.usableDecisions} |`,
    `| all-failed decisions skipped | ${selection.summary.allFailedDecisions} |`,
    `| incomplete decisions skipped | ${selection.summary.incompleteDecisions} |`,
    `| hard decisions selected | ${selection.summary.hardDecisions} |`,
    `| tasks touched | ${selection.summary.taskCount} |`,
    `| planned forks per sample | ${selection.summary.plannedForksPerSample} |`,
    "",
    "## Labels",
    "",
    "| label | decisions |",
    "| --- | ---: |",
    ...labels,
    "",
  ].join("\n");
  await writeFile(join(reportsDir, "hard-forks.summary.md"), markdown, "utf8");
}

async function writeMergeReports(summary: MergeSummary, reportsDir: string): Promise<void> {
  await writeJson(join(reportsDir, "verified-decision-merge.json"), summary);
  const decisionRows = summary.decisions.map((row) => (
    `| \`${row.decisionId}\` | \`${row.sourceLabel}\` | \`${row.verifiedLabel}\` | ${row.changed} | `
    + `${row.perRunLabelStatus.join(", ")} |`
  ));
  const markdown = [
    "# Verified Decision Merge",
    "",
    "| metric | value |",
    "| --- | ---: |",
    `| selected decisions | ${summary.selectedDecisions} |`,
    `| rewritten rows | ${summary.rewrittenRows} |`,
    `| rewritten files | ${summary.rewrittenFiles} |`,
    `| labels changed | ${summary.changedLabels} |`,
    "",
    "## Decisions",
    "",
    "| decision | source | verified | changed | statuses |",
    "| --- | --- | --- | ---: | --- |",
    ...decisionRows,
    "",
  ].join("\n");
  await writeFile(join(reportsDir, "verified-decision-merge.md"), markdown, "utf8");
}

async function loadTaskOrder(runDir: string): Promise<Map<string, number>> {
  const batch = JSON.parse(await readFile(join(runDir, "batch.json"), "utf8")) as {
    tasks?: Array<{ taskId?: unknown; index?: unknown }>;
  };
  const order = new Map<string, number>();
  for (const [fallback, task] of (batch.tasks ?? []).entries()) {
    if (typeof task.taskId !== "string") continue;
    order.set(task.taskId, typeof task.index === "number" ? task.index : fallback);
  }
  return order;
}

async function decisionFiles(runDir: string): Promise<string[]> {
  const tasksDir = join(runDir, "tasks");
  const tasks = await readdir(tasksDir);
  return tasks.sort().flatMap((taskId) => {
    const path = join(tasksDir, taskId, "result", "decisions.jsonl");
    return existsSync(path) ? [path] : [];
  });
}

async function loadDecisions(runDir: string): Promise<Map<string, RouterDatasetDecision>> {
  const decisions = new Map<string, RouterDatasetDecision>();
  for (const path of await decisionFiles(runDir)) {
    for (const decision of await readJsonl<RouterDatasetDecision>(path)) {
      decisions.set(decision.decisionId, decision);
    }
  }
  return decisions;
}

function preferredLabel(decision: RouterDatasetDecision): string | null {
  if (decision.label.preferredModel) return modelConfigId(decision.label.preferredModel);
  const passing = new Set((decision.label.passingModels ?? []).map(modelMatchKey));
  const preferred = decision.candidates.find((candidate) => passing.has(modelMatchKey(candidate.model)));
  return preferred ? modelConfigId(preferred.model) : null;
}

function cloneModelRef(model: ModelRef): ModelRef {
  return { ...model };
}

function increment(counts: Map<string, number>, key: string): void {
  counts.set(key, (counts.get(key) ?? 0) + 1);
}

function positiveIntegerFlag(
  flags: Record<string, string | boolean | string[]>,
  name: string,
  fallback: number,
): number {
  const value = numberFlag(flags, name, fallback) ?? fallback;
  if (!Number.isInteger(value) || value <= 0) throw new Error(`--${name} must be a positive integer`);
  return value;
}

function nonNegativeIntegerFlag(
  flags: Record<string, string | boolean | string[]>,
  name: string,
  fallback: number,
): number {
  const value = numberFlag(flags, name, fallback) ?? fallback;
  if (!Number.isInteger(value) || value < 0) throw new Error(`--${name} must be a non-negative integer`);
  return value;
}

async function readJsonl<T>(path: string): Promise<T[]> {
  return (await readFile(path, "utf8"))
    .split(/\r?\n/)
    .filter((line) => line.trim())
    .map((line) => JSON.parse(line) as T);
}

async function writeJsonl(path: string, rows: readonly unknown[]): Promise<void> {
  await mkdir(dirname(path), { recursive: true });
  await writeFile(path, rows.map((row) => JSON.stringify(row)).join("\n") + "\n", "utf8");
}

async function writeJson(path: string, value: unknown): Promise<void> {
  await mkdir(dirname(path), { recursive: true });
  await writeFile(path, `${JSON.stringify(value, null, 2)}\n`, "utf8");
}

if (isMainModule(import.meta.url)) {
  main(process.argv.slice(2)).catch((error: unknown) => {
    process.stderr.write(`${error instanceof Error ? error.message : String(error)}\n`);
    process.exit(1);
  });
}
