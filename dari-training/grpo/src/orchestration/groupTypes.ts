import type { AnonymousEvalScoreFormat } from "@mupt-ai/dari-router/policy-engine";

import type { SandboxRunOptions } from "../agent/types.js";
import type { TrajectoryRunManager } from "../sandbox/runtime.js";
import type { JsonObject } from "../types.js";
import type { GrpoEvalPermutation } from "./evalPermutation.js";
import type { GrpoPolicyClient } from "./policyClient.js";
import type { GrpoPolicyUpdateResult } from "./policyProtocol.js";
import type { GrpoRewardGroup } from "./reward.js";
import type { ProductionRoutingExperiment } from "../routing/productionRouting.js";

export interface RunGrpoTaskGroupOptions {
  groupId: string;
  outDir: string;
  run: SandboxRunOptions;
  manager: TrajectoryRunManager;
  experiment: ProductionRoutingExperiment;
  // Whether the router imputes eval scores; widens candidate coverage
  // eligibility to any measured row for the candidate's model.
  imputeEvalScores?: boolean;
  evalPermutation: GrpoEvalPermutation;
  policyClient: GrpoPolicyClient;
  trajectoryCount: number;
  trajectoryConcurrency: number;
  updatePolicy?: boolean;
  agentStepPenaltyWeight?: number;
  thinkingTokenPenaltyWeight?: number;
  preferenceBonusWeight?: number;
  preferredModels?: string[];
  routerHistoryCharBudget?: number;
  // Turn commitments offered to the policy; absent or empty routes per turn.
  leaseTurns?: number[];
  // Turns before lease expiry at which the next decision's observation is
  // captured, mirroring a deployment that prefetches the reroute.
  decisionTurnLag?: number;
  // Benchmark evidence shown to the policy: candidate-relative standing
  // (default) or raw leaderboard scores.
  evalScoreFormat?: AnonymousEvalScoreFormat;
}

export interface GrpoGroupResult extends JsonObject {
  schemaVersion: 1;
  kind: "grpo_group_result";
  groupId: string;
  taskId: string;
  groupSeed: number;
  trajectoryCount: number;
  policyVersion: number;
  nextPolicyVersion: number;
  totalCostUsd: number;
  rewardGroup: GrpoRewardGroup | null;
  policyUpdate: GrpoPolicyUpdateResult | null;
  createdAt: string;
}
