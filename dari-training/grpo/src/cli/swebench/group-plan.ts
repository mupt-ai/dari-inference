import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { isHarborRow, requiredHarborRow } from "../../adapters/harbor/harbor_rows.js";
import {
  normalizeTaskRows,
  requiredRowString,
  type SwebenchTaskRow,
} from "../../adapters/swebench/swebench_rows.js";

interface GrpoGroupPlanPayload {
  schemaVersion: 1;
  kind: "grpo_group_plan";
  groups: Array<{ seed: number; row: SwebenchTaskRow }>;
}

export interface GrpoGroupPlanConfig {
  path: string;
  sha256: string;
  rows: SwebenchTaskRow[];
  groupSeeds: number[];
  swebenchGroupCount: number;
  harborGroupCount: number;
  harborDataset: string | undefined;
}

export function resolveGroupPlan(path: string | undefined): GrpoGroupPlanConfig | undefined {
  if (path === undefined) return undefined;
  const resolvedPath = resolve(path);
  const bytes = readFileSync(resolvedPath);
  const parsed = JSON.parse(bytes.toString("utf8")) as Partial<GrpoGroupPlanPayload>;
  if (parsed.schemaVersion !== 1 || parsed.kind !== "grpo_group_plan") {
    throw new Error("--group-plan must be a schemaVersion 1 grpo_group_plan");
  }
  if (!Array.isArray(parsed.groups) || parsed.groups.length === 0) {
    throw new Error("--group-plan must contain at least one group");
  }

  const rawRows: unknown[] = [];
  const groupSeeds: number[] = [];
  for (const [index, group] of parsed.groups.entries()) {
    if (!isRecord(group)) throw new Error(`Group plan entry ${index + 1} must be an object`);
    const seed = group.seed;
    if (!Number.isSafeInteger(seed) || (seed as number) <= 0) {
      throw new Error(`Group plan entry ${index + 1} seed must be a positive safe integer`);
    }
    rawRows.push(group.row);
    groupSeeds.push(seed as number);
  }
  const rows = normalizeTaskRows(rawRows);
  validateRows(rows);
  const harborRows = rows.filter(isHarborRow).map(requiredHarborRow);
  const harborDatasets = new Set(harborRows.map((row) => row._harbor_dataset));
  const harborRevisions = new Set(harborRows.map((row) => row._harbor_revision));
  if (harborDatasets.size > 1 || harborRevisions.size > 1) {
    throw new Error("Group plan Harbor rows must share one dataset and revision");
  }

  return {
    path: resolvedPath,
    sha256: createHash("sha256").update(bytes).digest("hex"),
    rows,
    groupSeeds,
    swebenchGroupCount: rows.length - harborRows.length,
    harborGroupCount: harborRows.length,
    harborDataset: harborRows[0]?._harbor_dataset,
  };
}

export function assertGroupPlanCandidateSets(
  plan: GrpoGroupPlanConfig | undefined,
  candidateSetKeys: readonly string[],
): void {
  if (plan === undefined) return;
  const allowed = new Set(candidateSetKeys);
  const missing = new Set<string>();
  for (const row of plan.rows) {
    const candidateSet = row["_candidate_set"];
    if (candidateSet === undefined) {
      if (allowed.size > 0) {
        throw new Error(
          `Group plan task ${requiredRowString(row, "instance_id")} is missing _candidate_set`,
        );
      }
      continue;
    }
    if (typeof candidateSet !== "string" || candidateSet.length === 0) {
      throw new Error("Group plan _candidate_set values must be non-empty strings");
    }
    if (!allowed.has(candidateSet)) missing.add(candidateSet);
  }
  if (missing.size > 0) {
    throw new Error(`Group plan references missing candidate sets: ${[...missing].join(", ")}`);
  }
}

function validateRows(rows: SwebenchTaskRow[]): void {
  const keys = new Set<string>();
  for (const row of rows) {
    const instanceId = requiredRowString(row, "instance_id");
    const candidateSet = row["_candidate_set"];
    if (
      candidateSet !== undefined &&
      (typeof candidateSet !== "string" || candidateSet.length === 0)
    ) {
      throw new Error(`Group plan task ${instanceId} has an invalid _candidate_set`);
    }
    const key = candidateSet === undefined ? instanceId : `${instanceId}--${candidateSet}`;
    if (keys.has(key)) throw new Error(`Group plan contains duplicate task key ${key}`);
    keys.add(key);
    if (isHarborRow(row)) {
      const harbor = requiredHarborRow(row);
      if (!harbor._harbor_dataset || !harbor._harbor_revision) {
        throw new Error(
          `Group plan Harbor task ${instanceId} requires a dataset and revision`,
        );
      }
    }
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
