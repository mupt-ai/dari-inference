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
