import type { AgentMessage } from "@earendil-works/pi-agent-core";
import type { StreamFn } from "@earendil-works/pi-agent-core";
import type { SnapshotSandboxManager } from "../sandbox/runtime.js";
import type { SandboxRoutingInput } from "./types.js";
import type { SandboxModelCallStatus, SandboxNodeState, SandboxPolicy, SandboxTrajectoryRecord, SandboxTurnRecord, SandboxRunOptions } from "./types.js";
import type { ModelRef } from "../types.js";

export interface SnapshotRef {
  snapshotId: string;
  depth: number;
}

export type TrajectorySandboxManager = SnapshotSandboxManager;

export interface ModelTurnSelection {
  modelRef: ModelRef;
  streamFn?: StreamFn | undefined;
  resolvedModelRef?: (() => ModelRef | undefined) | undefined;
}

export interface RunTrajectoryOptions {
  manager: TrajectorySandboxManager;
  runId: string;
  run: SandboxRunOptions;
  trajectoryId: string;
  policy: SandboxPolicy;
  start: SnapshotRef;
  modelForTurn: (
    turnIndex: number,
    state: SandboxNodeState,
  ) => ModelRef | ModelTurnSelection | Promise<ModelRef | ModelTurnSelection>;
  artifactsRoot: string;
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

export interface TrajectoryArtifactPaths {
  turnsPath: string;
  trajectoriesPath: string;
  artifactsRoot: string;
}
