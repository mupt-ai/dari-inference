import { existsSync } from "node:fs";
import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { refreshDecisionLabelsForPaths, type DecisionRefreshPathRecord } from "../../agent/decisionsRefresh.js";
import { writeTextAtomically } from "../../storage/jsonl.js";
import type { ModelRef } from "../../types.js";

export interface ReverifyTrainingContext {
  resultDir: string;
  reverifyDir: string;
  bestModel: ModelRef;
  runJson: Record<string, unknown>;
  testCommandHash: string;
}

export interface TrainingExportResult {
  written: boolean;
  exampleCount: number;
  inputExampleCount: number;
  skippedExampleCount: number;
  outputDir?: string | undefined;
  reason?: string | undefined;
}

export interface ReverifyRecordForRelabel {
  status: "passed" | "failed" | "error";
  testsPassed?: boolean | undefined;
  testExitCode?: number | null | undefined;
}

export interface ReverifyPathRecord extends DecisionRefreshPathRecord {
  branchFromTurn?: number | undefined;
  branchModel?: ModelRef | undefined;
}

interface PathRecordsSnapshot {
  records: ReverifyPathRecord[];
  contents: string;
}

export async function skippedTrainingExport(context: ReverifyTrainingContext, reason: string): Promise<TrainingExportResult> {
  void context;
  return {
    written: false,
    inputExampleCount: 0,
    skippedExampleCount: 0,
    exampleCount: 0,
    reason,
  };
}

/**
 * Applies reverified verifier outcomes to paths.jsonl and recomputes the
 * decisions.jsonl labels from the updated path rows. Raw context files are
 * never rewritten: reverify rewrites paths and decisions only.
 */
export async function exportReverifiedTraining(options: {
  context: ReverifyTrainingContext;
  records: Map<string, ReverifyRecordForRelabel>;
}): Promise<TrainingExportResult> {
  const snapshot = await readPathRecords(options.context.resultDir);
  if (snapshot === undefined) return await skippedTrainingExport(options.context, "raw_context_paths_missing");
  const relabeledPaths = snapshot.records.map((path) => relabeledPathRecord(path, options.records));
  let wrotePaths = false;
  try {
    const refreshed = await refreshDecisionLabelsForPaths({
      resultDir: options.context.resultDir,
      paths: relabeledPaths,
      beforeWrite: async () => {
        await writePathRecords(options.context.resultDir, relabeledPaths);
        wrotePaths = true;
      },
    });
    // A run without decisions still benefits from corrected verifier outcomes.
    // An unreadable decisions file must leave both artifacts untouched rather
    // than exposing new paths beside stale labels.
    if (!refreshed.refreshed && refreshed.reason === "decisions_file_missing") {
      await writePathRecords(options.context.resultDir, relabeledPaths);
    }
    return {
      written: refreshed.refreshed,
      inputExampleCount: refreshed.decisionCount,
      skippedExampleCount: 0,
      exampleCount: refreshed.usableCount,
      outputDir: options.context.resultDir,
      ...(refreshed.refreshed ? {} : { reason: refreshed.reason ?? "decisions_not_refreshed" }),
    };
  } catch (error) {
    if (wrotePaths) await writeTextAtomically(join(options.context.resultDir, "paths.jsonl"), snapshot.contents);
    throw error;
  }
}

async function readPathRecords(resultDir: string): Promise<PathRecordsSnapshot | undefined> {
  const path = join(resultDir, "paths.jsonl");
  if (!existsSync(path)) return undefined;
  try {
    const contents = await readFile(path, "utf8");
    const records: ReverifyPathRecord[] = [];
    for (const line of contents.split(/\r?\n/).filter((candidate) => candidate.trim().length > 0)) {
      const record = parsePathRecord(JSON.parse(line) as unknown);
      if (record === undefined) return undefined;
      records.push(record);
    }
    return { records, contents };
  } catch {
    return undefined;
  }
}

function relabeledPathRecord(path: ReverifyPathRecord, records: ReadonlyMap<string, ReverifyRecordForRelabel>): ReverifyPathRecord {
  const record = records.get(path.pathId);
  if (record === undefined) return path;
  if (record.status === "error") return { ...path, status: "test_error", test: undefined };
  return {
    ...path,
    status: "completed",
    test: {
      passed: record.testsPassed === true,
      exitCode: record.testExitCode ?? null,
    },
  };
}

async function writePathRecords(resultDir: string, paths: ReverifyPathRecord[]): Promise<void> {
  const serialized = paths.map((path) => JSON.stringify(compactObject({ ...path }))).join("\n") + (paths.length === 0 ? "" : "\n");
  await writeTextAtomically(join(resultDir, "paths.jsonl"), serialized);
}

function parsePathRecord(value: unknown): ReverifyPathRecord | undefined {
  if (!isRecord(value) || typeof value.pathId !== "string") return undefined;
  return compactObject({
    ...value,
    pathId: value.pathId,
    status: typeof value.status === "string" ? value.status : undefined,
    branchFromTurn: typeof value.branchFromTurn === "number" ? value.branchFromTurn : undefined,
    branchModel: parseModelRef(value.branchModel),
    test: parseTestRecord(value.test),
  }) as ReverifyPathRecord;
}

function parseModelRef(value: unknown): ModelRef | undefined {
  if (!isRecord(value) || typeof value.provider !== "string" || typeof value.model !== "string") return undefined;
  if (typeof value.thinkingLevel !== "string") return { provider: value.provider, model: value.model };
  return { provider: value.provider, model: value.model, thinkingLevel: value.thinkingLevel as NonNullable<ModelRef["thinkingLevel"]> };
}

function parseTestRecord(value: unknown): ReverifyPathRecord["test"] {
  if (!isRecord(value)) return undefined;
  return {
    ...(typeof value.passed === "boolean" ? { passed: value.passed } : {}),
    ...(typeof value.exitCode === "number" || value.exitCode === null ? { exitCode: value.exitCode } : {}),
  };
}

function compactObject<T extends Record<string, unknown>>(value: T): T {
  for (const key of Object.keys(value)) {
    if (value[key] === undefined) delete value[key];
  }
  return value;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}
