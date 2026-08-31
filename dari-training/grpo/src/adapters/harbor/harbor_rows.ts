import type { SwebenchTaskRow } from "../swebench/swebench_rows.js";
import { HARBOR_TASK_SOURCE } from "./defaults.js";

/**
 * A Harbor task rides through the frozen run state as a task row so resume,
 * seeding, and policy-continuity machinery stay source-agnostic. The
 * `_task_source` discriminant is what routes it to the Harbor preparation
 * path; plain SWE-bench rows never carry it.
 */
export interface HarborTaskRow extends Record<string, unknown> {
  instance_id: string;
  _task_source: typeof HARBOR_TASK_SOURCE;
  _harbor_dataset: string;
  _harbor_revision: string;
}

export function isHarborRow(row: SwebenchTaskRow): row is HarborTaskRow {
  return row["_task_source"] === HARBOR_TASK_SOURCE;
}

export function harborRow(taskId: string, dataset: string, revision: string): HarborTaskRow {
  if (!taskId || !dataset || !revision) {
    throw new Error("Harbor task rows require a task id, dataset, and revision");
  }
  return {
    instance_id: taskId,
    _task_source: HARBOR_TASK_SOURCE,
    _harbor_dataset: dataset,
    _harbor_revision: revision,
  };
}

export function requiredHarborRow(row: SwebenchTaskRow): HarborTaskRow {
  if (!isHarborRow(row)) throw new Error("Expected a Harbor task row");
  return row;
}
