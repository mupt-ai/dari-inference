import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { basename, join, resolve } from "node:path";


import {
  FIXED_TURN_COST_PROJECTED_TURNS,
  parseAnonymousEvalScoreFormat,
  type AnonymousEvalScoreFormat,
} from "@mupt-ai/dari-router/policy-engine";

import { DEFAULT_HARBOR_DATASET } from "../../adapters/harbor/defaults.js";
import type { JsonObject } from "../../types.js";
import { DEFAULT_SWEBENCH_MAX_TURNS } from "../../adapters/swebench/defaults.js";
import { defaultRunId } from "../../utils/ids.js";
import {
  booleanFlag,
  numberFlag,
  requiredStringFlag,
  stringFlag,
  stringListFlag,
  stringValueFlag,
  type Flags,
} from "../args.js";
import {
  assertGroupPlanCandidateSets,
  resolveGroupPlan,
  type GrpoGroupPlanConfig,
} from "./group-plan.js";

const DEFAULT_TASK_COUNT = 10;
const MAX_TRAINING_TASK_COUNT = 40;
const MAX_EVALUATION_TASK_COUNT = 12;
const MAX_HARBOR_TASK_COUNT = 47;
const MAX_TOTAL_TASK_COUNT = 60;
const MAX_TOTAL_GROUP_COUNT = 120;
const DEFAULT_TRAJECTORY_COUNT = 6;
const DEFAULT_BUDGET_USD = 200;
const DEFAULT_SEED = 42;
const DEFAULT_POLICY_TIMEOUT_MS = 60 * 60 * 1_000;

export const GRPO_RUN_FLAGS = [
  "router-id",
  "organization-id",
  "policy-endpoint",
  "policy-token-env",
  "policy-timeout-ms",
  "run-id",
  "out-dir",
  "group-plan",
  "instance-id",
  "instances-file",
  "rows-file",
  "row-file-template",
  "offset",
  "limit",
  "tasks",
  "harbor-tasks",
  "harbor-dataset",
  "eval-pool",
  "eval-catalog",
  "candidate-sets",
  "sets-per-task",
  "trajectories",
  "trajectory-concurrency",
  "max-turns",
  "budget-usd",
  "stop-after-tasks",
  "seed",
  "group-seeds",
  "evaluation",
  "continue-grpo-checkpoint",
  "frozen-resolve",
  "agent-step-penalty-weight",
  "lease-turns",
  "decision-turn-lag",
  "eval-score-format",
  "thinking-token-penalty-weight",
  "preference-bonus-weight",
  "preferred-models",
  "router-history-char-budget",
  "no-progress",
  "verbose",
] as const;

export interface RunGrpoOptions {
  mode: "train" | "evaluation";
  continueGrpoCheckpoint: boolean;
  routerId: string;
  organizationId: string;
  frozenResolvePath: string | undefined;
  frozenResolveSha256: string | undefined;
  policyEndpoint: string;
  policyBearerToken: string | undefined;
  policyTimeoutMs: number;
  runId: string;
  outDir: string;
  groupPlan: GrpoGroupPlanConfig | undefined;
  taskCount: number;
  harborTaskCount: number;
  harborDataset: string;
  totalTaskCount: number;
  evalPool: GrpoEvalPoolConfig | undefined;
  evalCatalog: GrpoEvalCatalogConfig | undefined;
  candidateSets: GrpoCandidateSet[] | undefined;
  setsPerTask: number;
  trajectoryCount: number;
  trajectoryConcurrency: number;
  maxTurns: number;
  budgetUsd: number;
  stopAfterTaskCount: number | undefined;
  seed: number;
  groupSeeds: number[];
  agentStepPenaltyWeight: number;
  leaseTurns: number[];
  decisionTurnLag: number;
  // How the policy prompt shows benchmark evidence: each benchmark's raw
  // leaderboard value ("raw", the training default) or candidate-relative
  // rank and z-score ("standing", what production prompts with today).
  evalScoreFormat: AnonymousEvalScoreFormat;
  thinkingTokenPenaltyWeight: number;
  preferenceBonusWeight: number;
  preferredModels: string[];
  routerHistoryCharBudget: number | undefined;
  verbose: boolean;
}

export function resolveOptions(flags: Flags): RunGrpoOptions {
  const mode = booleanFlag(flags, "evaluation") ? "evaluation" : "train";
  const continueGrpoCheckpoint = booleanFlag(flags, "continue-grpo-checkpoint");
  const explicitRunId = stringValueFlag(flags, "run-id");
  const generatedRunId = explicitRunId ?? defaultRunId("swebench_grpo");
  const outDir = resolve(stringValueFlag(flags, "out-dir") ?? join("runs", generatedRunId));
  const runId = explicitRunId ?? basename(outDir);
  const groupPlan = resolveGroupPlan(stringValueFlag(flags, "group-plan"));
  if (groupPlan !== undefined) assertGroupPlanSelectionFlags(flags);

  const taskCount = groupPlan?.swebenchGroupCount ?? positiveInteger(
    numberFlag(flags, "tasks") ?? DEFAULT_TASK_COUNT,
    "tasks",
  );
  const minimumTaskCount = mode === "evaluation" ? 1 : 8;
  const maximumTaskCount = mode === "evaluation"
    ? MAX_EVALUATION_TASK_COUNT
    : MAX_TRAINING_TASK_COUNT;
  if (
    groupPlan === undefined &&
    (taskCount < minimumTaskCount || taskCount > maximumTaskCount)
  ) {
    throw new Error(
      `--tasks must be between ${minimumTaskCount} and ${maximumTaskCount} in ${mode} mode`,
    );
  }
  const harborTaskFlag = numberFlag(flags, "harbor-tasks") ?? 0;
  const harborTaskCount = groupPlan?.harborGroupCount ?? (
    harborTaskFlag === 0 ? 0 : positiveInteger(harborTaskFlag, "harbor-tasks")
  );
  if (harborTaskCount > MAX_HARBOR_TASK_COUNT) {
    throw new Error(`--harbor-tasks must be at most ${MAX_HARBOR_TASK_COUNT}`);
  }
  const requestedHarborDataset = stringValueFlag(flags, "harbor-dataset");
  const harborDataset =
    requestedHarborDataset ?? groupPlan?.harborDataset ?? DEFAULT_HARBOR_DATASET;
  if (
    requestedHarborDataset !== undefined &&
    groupPlan?.harborDataset !== undefined &&
    requestedHarborDataset !== groupPlan.harborDataset
  ) {
    throw new Error(
      `--harbor-dataset ${requestedHarborDataset} does not match group plan dataset ` +
        groupPlan.harborDataset,
    );
  }
  const baseTaskCount = taskCount + harborTaskCount;
  if (baseTaskCount > MAX_TOTAL_TASK_COUNT) {
    throw new Error(`--tasks plus --harbor-tasks must be at most ${MAX_TOTAL_TASK_COUNT}`);
  }
  const candidateSets = resolveCandidateSets(stringValueFlag(flags, "candidate-sets"));
  const evalCatalog = resolveEvalCatalog(stringValueFlag(flags, "eval-catalog"));
  if ((candidateSets?.length ?? 0) > 1 && evalCatalog === undefined) {
    throw new Error("Multi-set runs require --eval-catalog so every candidate set has score rows");
  }
  const setsPerTaskFlag = numberFlag(flags, "sets-per-task");
  if (candidateSets === undefined && setsPerTaskFlag !== undefined) {
    throw new Error("--sets-per-task requires --candidate-sets");
  }
  const setsPerTask = groupPlan !== undefined
    ? 1
    : candidateSets === undefined
      ? 1
      : positiveInteger(setsPerTaskFlag ?? 2, "sets-per-task");
  if (candidateSets !== undefined && setsPerTask > candidateSets.length) {
    throw new Error("--sets-per-task cannot exceed the number of candidate sets");
  }
  assertGroupPlanCandidateSets(groupPlan, candidateSets?.map((set) => set.key) ?? []);
  const totalTaskCount = groupPlan?.rows.length ?? baseTaskCount * setsPerTask;
  const minimumTotalTaskCount = mode === "evaluation" ? 1 : 8;
  if (groupPlan !== undefined && totalTaskCount < minimumTotalTaskCount) {
    throw new Error(
      `--group-plan must contain at least ${minimumTotalTaskCount} groups in ${mode} mode`,
    );
  }
  if (totalTaskCount > MAX_TOTAL_GROUP_COUNT) {
    throw new Error(
      `The run would contain ${totalTaskCount} task groups; the cap is ${MAX_TOTAL_GROUP_COUNT}`,
    );
  }

  const trajectoryCount = positiveInteger(
    numberFlag(flags, "trajectories") ?? (mode === "evaluation" ? 1 : DEFAULT_TRAJECTORY_COUNT),
    "trajectories",
  );
  const minimumTrajectoryCount = mode === "train" ? 2 : 1;
  if (trajectoryCount < minimumTrajectoryCount) {
    throw new Error(`--trajectories must be at least ${minimumTrajectoryCount}`);
  }
  const trajectoryConcurrency = positiveInteger(
    numberFlag(flags, "trajectory-concurrency") ?? trajectoryCount,
    "trajectory-concurrency",
  );
  if (trajectoryConcurrency > trajectoryCount) {
    throw new Error("--trajectory-concurrency cannot exceed --trajectories");
  }

  const budgetUsd = numberFlag(flags, "budget-usd") ?? DEFAULT_BUDGET_USD;
  if (!Number.isFinite(budgetUsd) || budgetUsd <= 0) {
    throw new Error("--budget-usd must be positive");
  }
  const stopAfterTaskFlag = numberFlag(flags, "stop-after-tasks");
  const stopAfterTaskCount = stopAfterTaskFlag === undefined
    ? undefined
    : positiveInteger(stopAfterTaskFlag, "stop-after-tasks");
  if (stopAfterTaskCount !== undefined && stopAfterTaskCount > totalTaskCount) {
    throw new Error("--stop-after-tasks cannot exceed the total selected task count");
  }
  const seed = positiveInteger(numberFlag(flags, "seed") ?? DEFAULT_SEED, "seed");
  const groupSeeds = groupPlan?.groupSeeds ?? resolveGroupSeeds(
    stringValueFlag(flags, "group-seeds"),
    totalTaskCount,
    seed,
  );
  const leaseTurns = (stringValueFlag(flags, "lease-turns") ?? "")
    .split(",")
    .map((entry) => entry.trim())
    .filter((entry) => entry.length > 0)
    .map((entry) => positiveInteger(Number(entry), "lease-turns"));
  if (new Set(leaseTurns).size !== leaseTurns.length) {
    throw new Error("--lease-turns must be unique");
  }
  // The prompt prices every action at the projected cost horizons; a lease
  // length without a matching projection would ask the policy to commit to a
  // horizon whose cost it cannot see.
  const unpriced = leaseTurns.filter(
    (turns) => !(FIXED_TURN_COST_PROJECTED_TURNS as readonly number[]).includes(turns),
  );
  if (unpriced.length > 0) {
    throw new Error(
      `--lease-turns must be priced cost horizons (${FIXED_TURN_COST_PROJECTED_TURNS.join(", ")}); ` +
        `got ${unpriced.join(", ")}`,
    );
  }
  const decisionTurnLag = leaseTurns.length === 0
    ? 0
    : positiveIntegerOrZero(numberFlag(flags, "decision-turn-lag") ?? 0, "decision-turn-lag");
  if (leaseTurns.length > 0 && decisionTurnLag >= Math.min(...leaseTurns)) {
    throw new Error("--decision-turn-lag must be shorter than the shortest lease");
  }
  const evalScoreFormat = parseAnonymousEvalScoreFormat(
    stringValueFlag(flags, "eval-score-format") ?? "raw",
    "--eval-score-format",
  );
  const agentStepPenaltyWeight = numberFlag(flags, "agent-step-penalty-weight") ?? 0;
  if (!Number.isFinite(agentStepPenaltyWeight) || agentStepPenaltyWeight < 0) {
    throw new Error("--agent-step-penalty-weight must be finite and non-negative");
  }
  const thinkingTokenPenaltyWeight = numberFlag(flags, "thinking-token-penalty-weight") ?? 0;
  if (!Number.isFinite(thinkingTokenPenaltyWeight) || thinkingTokenPenaltyWeight < 0) {
    throw new Error("--thinking-token-penalty-weight must be finite and non-negative");
  }
  const preferenceBonusWeight = numberFlag(flags, "preference-bonus-weight") ?? 0;
  if (!Number.isFinite(preferenceBonusWeight) || preferenceBonusWeight < 0) {
    throw new Error("--preference-bonus-weight must be finite and non-negative");
  }
  if (agentStepPenaltyWeight + thinkingTokenPenaltyWeight + preferenceBonusWeight >= 0.95) {
    throw new Error(
      "--agent-step-penalty-weight, --thinking-token-penalty-weight, and --preference-bonus-weight must sum to less than 0.95",
    );
  }
  const preferredModels = stringListFlag(flags, "preferred-models");
  if (preferenceBonusWeight > 0 && preferredModels.length === 0) {
    throw new Error("--preference-bonus-weight requires --preferred-models");
  }

  const historyBudgetFlag = numberFlag(flags, "router-history-char-budget");
  const routerHistoryCharBudget = historyBudgetFlag === undefined
    ? undefined
    : positiveInteger(historyBudgetFlag, "router-history-char-budget");
  if (routerHistoryCharBudget !== undefined && routerHistoryCharBudget < 512) {
    throw new Error("--router-history-char-budget must be at least 512");
  }

  const maxTurns = positiveInteger(
    numberFlag(flags, "max-turns") ?? DEFAULT_SWEBENCH_MAX_TURNS,
    "max-turns",
  );
  const policyTimeoutMs = positiveInteger(
    numberFlag(flags, "policy-timeout-ms") ?? DEFAULT_POLICY_TIMEOUT_MS,
    "policy-timeout-ms",
  );
  const frozenResolvePath = stringValueFlag(flags, "frozen-resolve");
  if (frozenResolvePath !== undefined && candidateSets !== undefined) {
    throw new Error("Use either --frozen-resolve or --candidate-sets, not both");
  }
  // The manifest pins the resolve by content so a resume cannot silently run
  // against a different candidate set, catalog, or pricing than launch froze.
  const frozenResolveSha256 = frozenResolvePath === undefined
    ? undefined
    : createHash("sha256").update(readFileSync(frozenResolvePath)).digest("hex");
  // A frozen resolve carries the organization and every routing input with it,
  // and skips router resolution entirely, so neither identifier is read.
  // routerId still namespaces prefix-hit hashes, so it only has to be stable
  // across the run, not real.
  const usesFrozenCredentials = frozenResolvePath !== undefined || candidateSets !== undefined;
  const organizationId = usesFrozenCredentials
    ? stringValueFlag(flags, "organization-id") ?? "frozen-resolve"
    : requiredStringFlag(flags, "organization-id");
  const routerId = usesFrozenCredentials
    ? stringValueFlag(flags, "router-id") ?? "frozen-resolve-router"
    : requiredStringFlag(flags, "router-id");
  const policyTokenEnv = stringFlag(flags, "policy-token-env") ?? "GRPO_POLICY_TOKEN";

  return {
    mode,
    continueGrpoCheckpoint,
    routerId,
    organizationId,
    frozenResolvePath,
    frozenResolveSha256,
    policyEndpoint: requiredStringFlag(flags, "policy-endpoint").replace(/\/$/, ""),
    policyBearerToken: process.env[policyTokenEnv],
    policyTimeoutMs,
    runId,
    outDir,
    groupPlan,
    taskCount,
    harborTaskCount,
    harborDataset,
    totalTaskCount,
    evalPool: resolveEvalPool(stringValueFlag(flags, "eval-pool")),
    evalCatalog,
    candidateSets,
    setsPerTask,
    trajectoryCount,
    trajectoryConcurrency,
    maxTurns,
    budgetUsd,
    stopAfterTaskCount,
    seed,
    groupSeeds,
    agentStepPenaltyWeight,
    leaseTurns,
    decisionTurnLag,
    evalScoreFormat,
    thinkingTokenPenaltyWeight,
    preferenceBonusWeight,
    preferredModels,
    routerHistoryCharBudget,
    verbose: booleanFlag(flags, "verbose"),
  };
}

function assertGroupPlanSelectionFlags(flags: Flags): void {
  const conflicting = [
    "instance-id",
    "instances-file",
    "rows-file",
    "row-file-template",
    "offset",
    "limit",
    "tasks",
    "harbor-tasks",
    "sets-per-task",
    "group-seeds",
  ].filter((name) => flags[name] !== undefined);
  if (conflicting.length > 0) {
    throw new Error(
      `--group-plan cannot be combined with selection flags: ${conflicting.map((name) => `--${name}`).join(", ")}`,
    );
  }
}

export interface GrpoCandidateSet {
  key: string;
  path: string;
  sha256: string;
}

/**
 * Frozen-resolve files, one per candidate set, pinned by content. The set key
 * is the file basename so group directories and manifests stay readable.
 */
function resolveCandidateSets(value: string | undefined): GrpoCandidateSet[] | undefined {
  if (value === undefined) return undefined;
  const paths = value.split(",").map((entry) => entry.trim()).filter(Boolean);
  if (paths.length < 2) {
    throw new Error("--candidate-sets needs at least two comma-separated resolve files");
  }
  const sets = paths.map((path) => ({
    key: basename(path).replace(/\.[^.]*$/, ""),
    path,
    sha256: createHash("sha256").update(readFileSync(path)).digest("hex"),
  }));
  if (new Set(sets.map((set) => set.key)).size !== sets.length) {
    throw new Error("--candidate-sets file basenames must be unique; they name the sets");
  }
  return sets;
}

export interface GrpoEvalPoolConfig {
  path: string;
  sha256: string;
  relevantIds: string[];
  distractorIds: string[];
  relevantRange: [number, number];
  distractorRange: [number, number];
}

// A frozen public-eval catalog that overrides the resolve-carried one when
// building the run's eval-permutation snapshot. Multi-set runs need this
// because each set's resolve filters the catalog to its own models; the
// snapshot must instead carry every set's rows (see unionCatalog.ts).
export interface GrpoEvalCatalogConfig {
  path: string;
  sha256: string;
  catalog: JsonObject[];
}

/**
 * A frozen eval pool: task-relevant cards plus deliberate distractors, with
 * per-group draw ranges. Pinned by content hash so a resume cannot silently
 * run against a different pool file.
 */
function resolveEvalPool(path: string | undefined): GrpoEvalPoolConfig | undefined {
  if (path === undefined) return undefined;
  const bytes = readFileSync(path);
  const parsed = JSON.parse(bytes.toString("utf8")) as {
    relevant?: unknown;
    distractors?: unknown;
    relevantRange?: unknown;
    distractorRange?: unknown;
  };
  const relevantIds = stringArray(parsed.relevant, "eval pool relevant");
  const distractorIds = stringArray(parsed.distractors, "eval pool distractors");
  return {
    path,
    sha256: createHash("sha256").update(bytes).digest("hex"),
    relevantIds,
    distractorIds,
    relevantRange: countRange(parsed.relevantRange, [5, 7], "relevantRange"),
    distractorRange: countRange(parsed.distractorRange, [3, 5], "distractorRange"),
  };
}

function resolveEvalCatalog(path: string | undefined): GrpoEvalCatalogConfig | undefined {
  if (path === undefined) return undefined;
  const bytes = readFileSync(path);
  const parsed = JSON.parse(bytes.toString("utf8")) as unknown;
  if (!Array.isArray(parsed)) {
    throw new Error("--eval-catalog must point to a JSON array of public eval cards");
  }
  return {
    path,
    sha256: createHash("sha256").update(bytes).digest("hex"),
    catalog: parsed as JsonObject[],
  };
}

function stringArray(value: unknown, label: string): string[] {
  if (!Array.isArray(value) || value.length === 0 || value.some((entry) => typeof entry !== "string" || entry.length === 0)) {
    throw new Error(`${label} must be a non-empty array of eval ids`);
  }
  return value as string[];
}

function countRange(value: unknown, fallback: [number, number], label: string): [number, number] {
  if (value === undefined) return fallback;
  if (!Array.isArray(value) || value.length !== 2) {
    throw new Error(`eval pool ${label} must be a [min, max] pair`);
  }
  const [minimum, maximum] = value as [unknown, unknown];
  if (typeof minimum !== "number" || typeof maximum !== "number") {
    throw new Error(`eval pool ${label} must contain numbers`);
  }
  return [positiveInteger(minimum, label), positiveInteger(maximum, label)];
}

function resolveGroupSeeds(value: string | undefined, taskCount: number, seed: number): number[] {
  if (value === undefined) {
    return Array.from({ length: taskCount }, (_, index) =>
      positiveInteger(seed + index, "group-seeds"),
    );
  }
  const seeds = value
    .split(",")
    .map((entry) => positiveInteger(Number(entry.trim()), "group-seeds"));
  if (seeds.length !== taskCount) {
    throw new Error(`--group-seeds must contain exactly ${taskCount} comma-separated seeds`);
  }
  return seeds;
}

function positiveIntegerOrZero(value: number, flag: string): number {
  if (!Number.isSafeInteger(value) || value < 0) {
    throw new Error(`--${flag} must be a non-negative safe integer`);
  }
  return value;
}


function positiveInteger(value: number, flag: string): number {
  if (!Number.isSafeInteger(value) || value <= 0) {
    throw new Error(`--${flag} must be a positive safe integer`);
  }
  return value;
}
