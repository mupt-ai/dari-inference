import { mkdir } from "node:fs/promises";
import { writeJson } from "../../storage/jsonl.js";
import type { SerializedError } from "../../types.js";
import { nowIso } from "../../utils/time.js";
import { knownTaskResults, resultCounts, type BatchTaskResult } from "./task-state.js";

export type BatchTerminalStatus = "completed" | "failed" | "aborted";

export interface BatchFinalFields {
  selectedTaskCount: number;
  attemptedTaskCount: number;
  completed: number;
  failed: number;
  skipped: number;
  unscheduled: number;
  statusPath: string;
  summaryPath: string;
  status: BatchTerminalStatus;
}

export async function writeBatchSummary(options: {
  outDir: string;
  summaryPath: string;
  statusPath: string;
  status: BatchTerminalStatus;
  startedAt: string;
  startedAtMs: number;
  selectedTaskCount: number;
  unscheduledTaskCount: number;
  resultsByIndex: Array<BatchTaskResult | undefined>;
  error?: SerializedError | undefined;
}): Promise<BatchFinalFields> {
  await mkdir(options.outDir, { recursive: true });
  const { finalFields, results, finishedAt, durationMs } = batchSummaryParts(options);
  await writeBatchSummaryFromParts({
    summaryPath: options.summaryPath,
    startedAt: options.startedAt,
    finishedAt,
    durationMs,
    finalFields,
    results,
    error: options.error,
  });
  return finalFields;
}

export function batchSummaryParts(options: {
  summaryPath: string;
  statusPath: string;
  status: BatchTerminalStatus;
  startedAtMs: number;
  selectedTaskCount: number;
  unscheduledTaskCount: number;
  resultsByIndex: Array<BatchTaskResult | undefined>;
}): { finalFields: BatchFinalFields; results: BatchTaskResult[]; finishedAt: string; durationMs: number } {
  const finishedAt = nowIso();
  const results = knownTaskResults(options.resultsByIndex);
  const counts = resultCounts(results);
  return {
    finalFields: {
      selectedTaskCount: options.selectedTaskCount,
      attemptedTaskCount: results.length,
      completed: counts.completed,
      failed: counts.failed,
      skipped: counts.skipped,
      unscheduled: options.unscheduledTaskCount,
      statusPath: options.statusPath,
      summaryPath: options.summaryPath,
      status: options.status,
    },
    results,
    finishedAt,
    durationMs: Date.now() - options.startedAtMs,
  };
}

export async function writeBatchSummaryFromParts(options: {
  summaryPath: string;
  startedAt: string;
  finishedAt: string;
  durationMs: number;
  finalFields: BatchFinalFields;
  results: BatchTaskResult[];
  error?: SerializedError | undefined;
}): Promise<void> {
  await writeJson(options.summaryPath, {
    schemaVersion: 1,
    kind: "sandbox_batch_summary",
    startedAt: options.startedAt,
    finishedAt: options.finishedAt,
    durationMs: options.durationMs,
    ...options.finalFields,
    results: options.results,
    ...(options.error === undefined ? {} : { error: options.error }),
  });
}
