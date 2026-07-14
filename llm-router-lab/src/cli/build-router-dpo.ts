#!/usr/bin/env node
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { assertKnownFlags, parseCli, requiredStringFlag, stringListFlag } from "./args.js";
import { isMainModule } from "./main-module.js";
import { buildDpoRow, type PreferenceReason, type RouterDpoRow } from "../dataset/router_dpo_dataset.js";
import type { RouterPolicyRow } from "../dataset/router_policy_dataset.js";
import { writeJson } from "../storage/jsonl.js";
import { nowIso } from "../utils/time.js";

const FLAGS = ["policy-data", "train-decision-ids", "out-dir"] as const;

export async function main(argv: string[]): Promise<void> {
  const { flags } = parseCli(["build-router-dpo", ...argv]);
  assertKnownFlags(flags, FLAGS, "build-router-dpo");
  const policyPaths = stringListFlag(flags, "policy-data");
  if (policyPaths.length === 0) throw new Error("--policy-data requires at least one policy JSONL path");
  const decisionIdsPath = requiredStringFlag(flags, "train-decision-ids");
  const outDir = requiredStringFlag(flags, "out-dir");

  const requestedIds = new Set(
    readJsonl<{ decisionId?: unknown }>(decisionIdsPath).map((row) => {
      if (typeof row.decisionId !== "string") throw new Error(`${decisionIdsPath} contains a row without decisionId`);
      return row.decisionId;
    }),
  );
  if (requestedIds.size === 0) throw new Error("--train-decision-ids must contain at least one decision");
  const fullRows = new Map<string, RouterPolicyRow>();
  for (const path of policyPaths) {
    for (const row of readJsonl<RouterPolicyRow>(path)) {
      if (row.meta.variant !== "full") continue;
      if (fullRows.has(row.meta.decisionId)) throw new Error(`duplicate full row for ${row.meta.decisionId}`);
      fullRows.set(row.meta.decisionId, row);
    }
  }
  const missing = [...requestedIds].filter((decisionId) => !fullRows.has(decisionId));
  if (missing.length > 0) {
    throw new Error(
      `missing ${missing.length} requested decisions, first: ${missing.slice(0, 5).join(", ")}`,
    );
  }

  const trainRows = [...requestedIds].map((decisionId) => buildDpoRow(fullRows.get(decisionId) as RouterPolicyRow));
  const trainTasks = new Set(trainRows.map((row) => row.meta.taskId));
  const actionCount = Math.max(...[...fullRows.values()].map((row) => row.outcomes.length));
  const excludedTrainTaskRows = [...fullRows.values()].filter(
    (row) => trainTasks.has(row.meta.taskId) && !requestedIds.has(row.meta.decisionId),
  );
  const taskDisjointRows = [...fullRows.values()].filter((row) => !trainTasks.has(row.meta.taskId));
  const evalRows = taskDisjointRows.filter((row) => row.outcomes.length === actionCount);
  mkdirSync(outDir, { recursive: true });
  writeFileSync(join(outDir, "train.jsonl"), toJsonl(trainRows), "utf8");
  writeFileSync(join(outDir, "eval.jsonl"), toJsonl(evalRows), "utf8");

  const reasonHistogram: Partial<Record<PreferenceReason, number>> = {};
  for (const row of trainRows) {
    for (const preference of row.preferences) {
      reasonHistogram[preference.reason] = (reasonHistogram[preference.reason] ?? 0) + 1;
    }
  }
  const stats = {
    schemaVersion: 1,
    kind: "router_dpo_dataset_stats",
    createdAt: nowIso(),
    policyData: policyPaths,
    trainDecisionIds: decisionIdsPath,
    train: {
      rows: trainRows.length,
      tasks: trainTasks.size,
      pairs: trainRows.reduce((sum, row) => sum + row.preferences.length, 0),
      allFailedRows: trainRows.filter((row) => row.outcomes.every((outcome) => outcome.passes === 0)).length,
      excludedSameTaskRows: excludedTrainTaskRows.length,
      reasonHistogram,
    },
    eval: {
      rows: evalRows.length,
      tasks: new Set(evalRows.map((row) => row.meta.taskId)).size,
      hardRows: evalRows.filter((row) => row.meta.hard).length,
      forcedRows: evalRows.filter((row) => row.meta.forced).length,
      droppedIncompleteRows: taskDisjointRows.length - evalRows.length,
      requiredCandidateCount: actionCount,
    },
  };
  await writeJson(join(outDir, "stats.json"), stats);
  console.log(
    `train rows=${stats.train.rows} tasks=${stats.train.tasks} pairs=${stats.train.pairs} `
    + `excluded-same-task=${stats.train.excludedSameTaskRows}`,
  );
  console.log(
    `eval rows=${stats.eval.rows} tasks=${stats.eval.tasks} `
    + `hard=${stats.eval.hardRows} forced=${stats.eval.forcedRows}`,
  );
  console.log(`wrote ${outDir}`);
}

function readJsonl<T>(path: string): T[] {
  return readFileSync(path, "utf8").split("\n").filter((line) => line.trim()).map((line) => JSON.parse(line) as T);
}

function toJsonl(rows: readonly (RouterDpoRow | RouterPolicyRow)[]): string {
  return rows.map((row) => JSON.stringify(row)).join("\n") + "\n";
}

if (isMainModule(import.meta.url)) {
  main(process.argv.slice(2)).catch((error: unknown) => {
    console.error(error instanceof Error ? error.message : String(error));
    process.exit(1);
  });
}
