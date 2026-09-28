import type { SwebenchTaskRow } from "../swebench/swebench_rows.js";
import { HARBOR_TASK_SOURCE } from "./defaults.js";

/**
 * A Harbor task rides through the frozen run state as a task row so resume,
 * seeding, and policy-continuity machinery stay source-agnostic. The
 * `_task_source` discriminant is what routes it to the Harbor preparation
 * path; plain SWE-bench rows never carry it. A task comes either from a
 * Hugging Face dataset pinned at a revision or from a local directory.
 */
export type HarborTaskRow = {
  instance_id: string;
  _task_source: typeof HARBOR_TASK_SOURCE;
} & (
  | { _harbor_dataset: string; _harbor_revision: string }
  // Copied into the run's harbor/ directory when the run was created.
  | { _harbor_local: true }
);

export function isHarborRow(row: SwebenchTaskRow): row is SwebenchTaskRow & HarborTaskRow {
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

export function localHarborRow(taskId: string): HarborTaskRow {
  if (!taskId) throw new Error("Local Harbor task rows require a task id");
  return { instance_id: taskId, _task_source: HARBOR_TASK_SOURCE, _harbor_local: true };
}

export function requiredHarborRow(row: SwebenchTaskRow): HarborTaskRow {
  if (!isHarborRow(row)) throw new Error("Expected a Harbor task row");
  return row;
}
