import type { AgentMessage } from "@earendil-works/pi-agent-core";
import type { SnapshotSandboxManager } from "../sandbox/runtime.js";
import type { SandboxRoutingInput } from "./types.js";
import type { SandboxModelCallStatus, SandboxPolicy, SandboxTrajectoryRecord, SandboxTurnRecord, SandboxRunOptions } from "./types.js";
import type { ModelRef } from "../types.js";

export interface SnapshotRef {
  snapshotId: string;
  depth: number;
}

export type TrajectorySandboxManager = SnapshotSandboxManager;

export interface RunTrajectoryOptions {
  manager: TrajectorySandboxManager;
  runId: string;
  search: SandboxRunOptions;
  trajectoryId: string;
  policy: SandboxPolicy;
  start: SnapshotRef;
  modelForTurn: (turnIndex: number) => ModelRef;
  bestModel: ModelRef;
  artifactsRoot: string;
  substitutionTurnIndex?: number | undefined;
  substitutionModel?: ModelRef | undefined;
}

export interface RunTrajectoryResult {
  record: SandboxTrajectoryRecord;
  preTurnSnapshots: SnapshotRef[];
  steps: TrajectoryStep[];
  turnCount: number;
  firstTurnModelCallStatus?: SandboxModelCallStatus | undefined;
}

export interface TrajectoryStep {
  input: SandboxRoutingInput;
  assistantMessage: AgentMessage;
  turn: SandboxTurnRecord;
  firstStepStatus: "ok" | "model_error";
}

export interface TreeSearchArtifactPaths {
  turnsPath: string;
  trajectoriesPath: string;
  artifactsRoot: string;
}
