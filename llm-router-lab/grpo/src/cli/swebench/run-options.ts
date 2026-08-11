import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { basename, join, resolve } from "node:path";

import { FIXED_TURN_COST_PROJECTED_TURNS } from "@mupt-ai/dari-router/policy-engine";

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

const DEFAULT_TASK_COUNT = 10;
const MAX_TRAINING_TASK_COUNT = 40;
const MAX_EVALUATION_TASK_COUNT = 12;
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
  "instance-id",
  "instances-file",
  "rows-file",
  "row-file-template",
  "offset",
  "limit",
  "tasks",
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
  taskCount: number;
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

  const taskCount = positiveInteger(numberFlag(flags, "tasks") ?? DEFAULT_TASK_COUNT, "tasks");
  const minimumTaskCount = mode === "evaluation" ? 1 : 8;
  const maximumTaskCount = mode === "evaluation"
    ? MAX_EVALUATION_TASK_COUNT
    : MAX_TRAINING_TASK_COUNT;
  if (taskCount < minimumTaskCount || taskCount > maximumTaskCount) {
    throw new Error(
      `--tasks must be between ${minimumTaskCount} and ${maximumTaskCount} in ${mode} mode`,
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
  if (stopAfterTaskCount !== undefined && stopAfterTaskCount > taskCount) {
    throw new Error("--stop-after-tasks cannot exceed --tasks");
  }
  const seed = positiveInteger(numberFlag(flags, "seed") ?? DEFAULT_SEED, "seed");
  const groupSeeds = resolveGroupSeeds(stringValueFlag(flags, "group-seeds"), taskCount, seed);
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
  // The manifest pins the resolve by content so a resume cannot silently run
  // against a different candidate set, catalog, or pricing than launch froze.
  const frozenResolveSha256 = frozenResolvePath === undefined
    ? undefined
    : createHash("sha256").update(readFileSync(frozenResolvePath)).digest("hex");
  // A frozen resolve carries the organization and every routing input with it,
  // and skips router resolution entirely, so neither identifier is read.
  // routerId still namespaces prefix-hit hashes, so it only has to be stable
  // across the run, not real.
  const organizationId = frozenResolvePath === undefined
    ? requiredStringFlag(flags, "organization-id")
    : stringValueFlag(flags, "organization-id") ?? "frozen-resolve";
  const routerId = frozenResolvePath === undefined
    ? requiredStringFlag(flags, "router-id")
    : stringValueFlag(flags, "router-id") ?? "frozen-resolve-router";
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
    taskCount,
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
    thinkingTokenPenaltyWeight,
    preferenceBonusWeight,
    preferredModels,
    routerHistoryCharBudget,
    verbose: booleanFlag(flags, "verbose"),
  };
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
