#!/usr/bin/env node
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { assertKnownFlags, numberFlag, parseCli, requiredStringFlag, stringFlag, stringListFlag } from "./args.js";
import { isMainModule } from "./main-module.js";
import type { RouterPolicyRow } from "../dataset/router_policy_dataset.js";
import {
  addCandidateRewards,
  type RouterRewardConfig,
  type RouterRewardRow,
  V1_ROUTER_REWARD,
} from "../dataset/router_reward_dataset.js";
import { writeJson } from "../storage/jsonl.js";
import { nowIso } from "../utils/time.js";

const FLAGS = [
  "policy-data",
  "out-dir",
  "failure-reward",
  "pass-reward",
  "cost-penalty",
  "forced-fallback-model",
  "required-decision-ids",
  "monitor-easy-decisions",
] as const;

export async function main(argv: string[]): Promise<void> {
  const { flags } = parseCli(["build-router-reward", ...argv]);
  assertKnownFlags(flags, FLAGS, "build-router-reward");
  const policyPaths = stringListFlag(flags, "policy-data");
  if (policyPaths.length === 0) throw new Error("--policy-data requires at least one policy JSONL path");
  const outDir = requiredStringFlag(flags, "out-dir");
  const forcedFallbackModel = stringFlag(flags, "forced-fallback-model");
  const requiredDecisionIdsPath = stringFlag(flags, "required-decision-ids");
  const requiredDecisionIds = requiredDecisionIdsPath
    ? new Set(readJsonl<{ decisionId?: unknown; meta?: { decisionId?: unknown } }>(requiredDecisionIdsPath).map((row) => {
      const decisionId = row.decisionId ?? row.meta?.decisionId;
      if (typeof decisionId !== "string") {
        throw new Error(`${requiredDecisionIdsPath} contains a row without decisionId`);
      }
      return decisionId;
    }))
    : new Set<string>();
  const reward: RouterRewardConfig = {
    failureReward: numberFlag(flags, "failure-reward", V1_ROUTER_REWARD.failureReward) as number,
    passReward: numberFlag(flags, "pass-reward", V1_ROUTER_REWARD.passReward) as number,
    costPenalty: numberFlag(flags, "cost-penalty", V1_ROUTER_REWARD.costPenalty) as number,
  };
  const monitorEasyDecisions = numberFlag(flags, "monitor-easy-decisions", 50) as number;
  if (!Number.isInteger(monitorEasyDecisions) || monitorEasyDecisions < 0) {
    throw new Error("--monitor-easy-decisions must be a non-negative integer");
  }

  const rows = policyPaths.flatMap((path) => readJsonl<RouterPolicyRow>(path));
  if (rows.length === 0) throw new Error("policy data is empty");
  const seenVariants = new Set<string>();
  const fullRows = new Map<string, RouterPolicyRow>();
  for (const row of rows) {
    const variantKey = `${row.meta.decisionId}\0${row.meta.offeredModels.join("|")}`;
    if (seenVariants.has(variantKey)) throw new Error(`duplicate offered variant for ${row.meta.decisionId}`);
    seenVariants.add(variantKey);
    if (row.meta.variant !== "full") continue;
    if (fullRows.has(row.meta.decisionId)) throw new Error(`duplicate full row for ${row.meta.decisionId}`);
    fullRows.set(row.meta.decisionId, row);
  }
  const rowDecisionIds = new Set(rows.map((row) => row.meta.decisionId));
  const missingFull = [...rowDecisionIds].filter((decisionId) => !fullRows.has(decisionId));
  if (missingFull.length > 0) {
    throw new Error(`decisions without full rows: ${missingFull.slice(0, 5).join(", ")}`);
  }
  const missingRequired = [...requiredDecisionIds].filter((decisionId) => !fullRows.has(decisionId));
  if (missingRequired.length > 0) {
    throw new Error(`missing ${missingRequired.length} required decisions: ${missingRequired.slice(0, 5).join(", ")}`);
  }

  const train = rows.map((row) => addCandidateRewards(row, reward, forcedFallbackModel));
  const full = [...fullRows.values()].sort((left, right) => left.meta.decisionId.localeCompare(right.meta.decisionId));
  const hard = full.filter((row) => row.meta.hard && !row.meta.forced);
  const forced = full.filter((row) => row.meta.forced);
  const easy = full.filter((row) => !row.meta.hard && !row.meta.forced);
  const monitorIds = new Set([
    ...requiredDecisionIds,
    ...hard.map((row) => row.meta.decisionId),
    ...forced.map((row) => row.meta.decisionId),
    ...easy
      .filter((row) => !requiredDecisionIds.has(row.meta.decisionId))
      .slice(0, monitorEasyDecisions)
      .map((row) => row.meta.decisionId),
  ]);
  const monitor = train.filter(
    (row) => row.meta.variant === "full" && monitorIds.has(row.meta.decisionId),
  );

  mkdirSync(outDir, { recursive: true });
  writeFileSync(join(outDir, "train.jsonl"), toJsonl(train), "utf8");
  writeFileSync(join(outDir, "monitor.jsonl"), toJsonl(monitor), "utf8");
  const variantCounts = new Map<string, number>();
  for (const row of train) {
    variantCounts.set(row.meta.decisionId, (variantCounts.get(row.meta.decisionId) ?? 0) + 1);
  }
  const stats = {
    schemaVersion: 1,
    kind: "router_expected_reward_dataset_stats",
    createdAt: nowIso(),
    policyData: policyPaths,
    ...(requiredDecisionIdsPath === undefined ? {} : { requiredDecisionIds: requiredDecisionIdsPath }),
    ...(forcedFallbackModel === undefined ? {} : { forcedFallbackModel }),
    reward,
    rows: train.length,
    decisions: full.length,
    hardDecisions: hard.length,
    easyDecisions: easy.length,
    forcedDecisions: forced.length,
    forcedFallbackRows: train.filter((row) => row.meta.forced && row.meta.referenceLabel === forcedFallbackModel).length,
    repeatedOutcomeDecisions: full.filter((row) => row.outcomes.some((outcome) => outcome.attempts > 1)).length,
    requiredDecisions: requiredDecisionIds.size,
    referenceLabelDecisions: full.filter((row) => row.meta.referenceLabel !== undefined).length,
    variantsPerDecision: summarizeNumbers([...variantCounts.values()]),
    monitor: {
      rows: monitor.length,
      requiredDecisions: monitor.filter((row) => requiredDecisionIds.has(row.meta.decisionId)).length,
      hardDecisions: monitor.filter((row) => row.meta.hard && !row.meta.forced).length,
      easyDecisions: monitor.filter((row) => !row.meta.hard && !row.meta.forced).length,
      forcedDecisions: monitor.filter((row) => row.meta.forced).length,
    },
  };
  await writeJson(join(outDir, "stats.json"), stats);
  console.log(
    `train rows=${stats.rows} decisions=${stats.decisions} hard=${stats.hardDecisions} `
    + `easy=${stats.easyDecisions} forced=${stats.forcedDecisions}`,
  );
  console.log(
    `reward fail=${reward.failureReward} pass=${reward.passReward} costPenalty=${reward.costPenalty}; `
    + `monitor=${monitor.length}`,
  );
  console.log(`wrote ${outDir}`);
}

function readJsonl<T>(path: string): T[] {
  return readFileSync(path, "utf8").split("\n").filter((line) => line.trim()).map((line) => JSON.parse(line) as T);
}

function toJsonl(rows: readonly RouterRewardRow[]): string {
  return rows.map((row) => JSON.stringify(row)).join("\n") + "\n";
}

function summarizeNumbers(values: readonly number[]): { min: number; p50: number; p95: number; max: number } {
  const sorted = [...values].sort((left, right) => left - right);
  const at = (fraction: number) => sorted[Math.min(sorted.length - 1, Math.floor(fraction * sorted.length))] ?? 0;
  return { min: sorted[0] ?? 0, p50: at(0.5), p95: at(0.95), max: sorted.at(-1) ?? 0 };
}

if (isMainModule(import.meta.url)) {
  main(process.argv.slice(2)).catch((error: unknown) => {
    console.error(error instanceof Error ? error.message : String(error));
    process.exit(1);
  });
}
