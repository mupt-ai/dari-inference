import { existsSync } from "node:fs";
import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { writeTextAtomically } from "../storage/jsonl.js";
import { RESULT_DECISIONS_FILE } from "./treeArtifacts.js";
import { decisionLabel } from "./decisions.js";
import type { SandboxDecisionCandidate, SandboxDecisionPathOutcome } from "./types.js";
import type { ModelRef } from "../types.js";

export interface DecisionRefreshPathRecord {
  pathId: string;
  status?: string | undefined;
  test?: { passed?: boolean | undefined; exitCode?: number | null | undefined } | undefined;
}

export interface DecisionRefreshResult {
  refreshed: boolean;
  decisionCount: number;
  usableCount: number;
  reason?: string | undefined;
}

/**
 * Recomputes every decisions.jsonl label from the given path outcomes while
 * keeping the recorded candidate sets and context references intact. Raw
 * context files are never touched: labels live only in decisions.jsonl.
 */
export async function refreshDecisionLabelsForPaths(options: {
  resultDir: string;
  paths: DecisionRefreshPathRecord[];
  /** Runs only after the decisions file has been parsed and new labels computed. */
  beforeWrite?: (() => Promise<void>) | undefined;
}): Promise<DecisionRefreshResult> {
  const decisionsPath = join(options.resultDir, RESULT_DECISIONS_FILE);
  if (!existsSync(decisionsPath)) return { refreshed: false, decisionCount: 0, usableCount: 0, reason: "decisions_file_missing" };

  const outcomes = new Map<string, SandboxDecisionPathOutcome>(
    options.paths.map((path) => [path.pathId, { status: path.status, test: path.test }]),
  );

  let rows: Array<Record<string, unknown>>;
  try {
    rows = (await readFile(decisionsPath, "utf8"))
      .split(/\r?\n/)
      .filter((line) => line.trim().length > 0)
      .map((line) => JSON.parse(line) as Record<string, unknown>);
  } catch {
    return { refreshed: false, decisionCount: 0, usableCount: 0, reason: "decisions_file_unreadable" };
  }

  const candidatesByRow: SandboxDecisionCandidate[][] = [];
  for (const row of rows) {
    const candidates = parseCandidates(row.candidates);
    if (candidates === undefined) {
      return { refreshed: false, decisionCount: 0, usableCount: 0, reason: "decision_candidates_invalid" };
    }
    candidatesByRow.push(candidates);
  }

  let usableCount = 0;
  const refreshedRows = rows.map((row, index) => {
    const label = decisionLabel(candidatesByRow[index]!, outcomes);
    if (label.labelStatus === "usable") usableCount += 1;
    return { ...row, label };
  });
  const serialized = refreshedRows.map((row) => JSON.stringify(row)).join("\n") + (refreshedRows.length === 0 ? "" : "\n");
  await options.beforeWrite?.();
  await writeTextAtomically(decisionsPath, serialized);
  return { refreshed: true, decisionCount: refreshedRows.length, usableCount };
}

function parseCandidates(value: unknown): SandboxDecisionCandidate[] | undefined {
  if (!Array.isArray(value)) return undefined;
  const candidates: SandboxDecisionCandidate[] = [];
  for (const entry of value) {
    if (!isRecord(entry) || typeof entry.pathId !== "string") return undefined;
    const model = parseModelRef(entry.model);
    if (model === undefined) return undefined;
    candidates.push({ model, pathId: entry.pathId });
  }
  return candidates;
}

function parseModelRef(value: unknown): ModelRef | undefined {
  if (!isRecord(value) || typeof value.provider !== "string" || typeof value.model !== "string") return undefined;
  if (typeof value.thinkingLevel !== "string") return { provider: value.provider, model: value.model };
  return { provider: value.provider, model: value.model, thinkingLevel: value.thinkingLevel as NonNullable<ModelRef["thinkingLevel"]> };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}
