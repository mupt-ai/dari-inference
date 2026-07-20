import { basename, join, resolve } from "node:path";

import { DEFAULT_SWEBENCH_MAX_TURNS } from "../../adapters/swebench/defaults.js";
import type { ProductionRouterIdentity } from "../../routing/productionRouting.js";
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
  "api-key-env",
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
  "seed",
  "group-seeds",
  "evaluation",
  "continue-grpo-checkpoint",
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
  identity: ProductionRouterIdentity;
  identityKind: "api_key" | "organization_id";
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
  seed: number;
  groupSeeds: number[];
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
  const seed = positiveInteger(numberFlag(flags, "seed") ?? DEFAULT_SEED, "seed");
  const groupSeeds = resolveGroupSeeds(stringValueFlag(flags, "group-seeds"), taskCount, seed);
  const preferenceBonusWeight = numberFlag(flags, "preference-bonus-weight") ?? 0;
  if (!Number.isFinite(preferenceBonusWeight) || preferenceBonusWeight < 0) {
    throw new Error("--preference-bonus-weight must be finite and non-negative");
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
  const organizationId = stringFlag(flags, "organization-id");
  const apiKeyEnv = stringFlag(flags, "api-key-env") ?? "DARI_ROUTER_API_KEY";
  const policyTokenEnv = stringFlag(flags, "policy-token-env") ?? "GRPO_POLICY_TOKEN";
  const apiKey = process.env[apiKeyEnv];
  let identity: ProductionRouterIdentity;
  let identityKind: RunGrpoOptions["identityKind"];
  if (organizationId !== undefined) {
    identity = { organizationId };
    identityKind = "organization_id";
  } else {
    if (apiKey === undefined) {
      throw new Error(`Missing --organization-id and ${apiKeyEnv} is not set`);
    }
    identity = { apiKey };
    identityKind = "api_key";
  }

  return {
    mode,
    continueGrpoCheckpoint,
    routerId: requiredStringFlag(flags, "router-id"),
    identity,
    identityKind,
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
    seed,
    groupSeeds,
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

function positiveInteger(value: number, flag: string): number {
  if (!Number.isSafeInteger(value) || value <= 0) {
    throw new Error(`--${flag} must be a positive safe integer`);
  }
  return value;
}
