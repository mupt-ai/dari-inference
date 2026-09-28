import type { SwebenchTaskRow } from "../swebench/swebench_rows.js";
import { HARBOR_TASK_SOURCE } from "./defaults.js";

/**
 * A Harbor task rides through the frozen run state as a task row so resume,
 * seeding, and policy-continuity machinery stay source-agnostic. The
 * `_task_source` discriminant is what routes it to the Harbor preparation
 * path; plain SWE-bench rows never carry it. A task comes either from a
 * directory of a Hugging Face dataset pinned at a revision or from a local
 * directory.
 */
export type HarborTaskRow = {
  instance_id: string;
  _task_source: typeof HARBOR_TASK_SOURCE;
  // The environment's startCommand, run in every restored sandbox.
  _harbor_start_command?: string | undefined;
} & (
  | { _harbor_dataset: string; _harbor_revision: string; _harbor_task_dir: string }
  // Copied into the run's harbor/ directory when the run was created.
  | { _harbor_local: true }
);

export function isHarborRow(row: SwebenchTaskRow): row is SwebenchTaskRow & HarborTaskRow {
  return row["_task_source"] === HARBOR_TASK_SOURCE;
}

// The task id is the task directory's name.
export function harborRow(dataset: string, revision: string, taskDir: string): HarborTaskRow {
  const taskId = taskDir.split("/").at(-1);
  if (!taskId || !dataset || !revision) {
    throw new Error("Harbor task rows require a dataset, revision, and task directory");
  }
  return {
    instance_id: taskId,
    _task_source: HARBOR_TASK_SOURCE,
    _harbor_dataset: dataset,
    _harbor_revision: revision,
    _harbor_task_dir: taskDir,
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
