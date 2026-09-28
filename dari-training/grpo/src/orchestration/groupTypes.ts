import type { SandboxRunOptions } from "../agent/types.js";
import type { LeaseConfig } from "../config.js";
import type { RouterEvalCard } from "../evals.js";
import type { TrajectoryRunManager } from "../sandbox/runtime.js";
import type { JsonObject } from "../types.js";
import type { GrpoPolicyClient } from "./policyClient.js";
import type { GrpoRewardGroup } from "./reward.js";
import type { ProductionRoutingExperiment } from "../routing/productionRouting.js";

export interface RunGrpoTaskGroupOptions {
  groupId: string;
  groupSeed: number;
  outDir: string;
  run: SandboxRunOptions;
  manager: TrajectoryRunManager;
  experiment: ProductionRoutingExperiment;
  evals: RouterEvalCard[];
  lease: LeaseConfig;
  policyClient: GrpoPolicyClient;
  trajectoryCount: number;
  trajectoryConcurrency: number;
  updatePolicy: boolean;
}

export interface GrpoGroupResult extends JsonObject {
  schemaVersion: 1;
  kind: "grpo_group_result";
  groupId: string;
  taskId: string;
  groupSeed: number;
  trajectoryCount: number;
  passedTrajectoryCount: number;
  // Every policy version the group's decisions sampled from; trajectories may
  // span an update that landed while they ran.
  policyVersions: number[];
  totalCostUsd: number;
  // Present when training; the group's decisions are in update-decisions.json
  // and join the update of the batch this group belongs to.
  rewardGroup: GrpoRewardGroup | null;
  createdAt: string;
}
