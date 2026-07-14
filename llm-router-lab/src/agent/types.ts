import type { AgentEvent, AgentMessage } from "@earendil-works/pi-agent-core";
import type { BaseSnapshotProgressEventType, BaseSnapshotProgressPhase } from "../sandbox/runtime.js";
import type {
  SandboxConfig,
  SandboxRootSnapshotCacheOptions,
  SandboxRootSnapshotCacheResult,
  SandboxTestFile,
} from "../sandbox/types.js";
import type { SandboxThinkingLevel } from "./thinking.js";
import type { JsonObject, ModelRef, TaskRef } from "../types.js";

export type {
  SandboxConfig,
  SandboxRootSnapshotCacheEntry,
  SandboxRootSnapshotCacheOptions,
  SandboxRootSnapshotCacheResult,
  SandboxTestFile,
} from "../sandbox/types.js";

export interface SandboxRunOptions {
  task: TaskRef;
  message: string;
  workingDir: string;
  outDir: string;
  sandbox: SandboxConfig;
  setupCommands?: string[] | undefined;
  setupMetadata?: JsonObject | undefined;
  uploadExcludes?: string[] | undefined;
  testCommand: string;
  testFiles?: SandboxTestFile[] | undefined;
  maxTurns: number;
  modelTimeoutMs?: number | undefined;
  toolTimeoutMs?: number | undefined;
  testTimeoutMs?: number | undefined;
  sandboxOperationTimeoutMs?: number | undefined;
  setupHeartbeatIntervalMs?: number | undefined;
  setupStaleWarningMs?: number | undefined;
  runId?: string | undefined;
  rootSnapshotCache?: SandboxRootSnapshotCacheOptions | undefined;
  resumeFromExisting?: boolean | undefined;
  /**
   * Task-specific verifier grading. When set, the recorded test outcome uses
   * this verdict instead of the raw exit code (official eval scripts can end
   * with cleanup commands that mask the test exit code). Throwing marks the
   * path test_error so no unproven label is recorded.
   */
  gradeTest?: ((result: SandboxTestResult) => Promise<boolean>) | undefined;
  onProgress?: ((event: SandboxRunProgressEvent) => void | Promise<void>) | undefined;
}

export interface SandboxBaselineOptions extends SandboxRunOptions {
  bestModel: ModelRef;
}

export interface SandboxForkOptions extends SandboxRunOptions {
  bestModel: ModelRef;
  models: ModelRef[];
  forkSamplePct?: number | undefined;
  sandboxConcurrency?: number | undefined;
  forkTurns?: number[] | undefined;
  /** Re-execute planned fork jobs even when completed branch rows exist. */
  rerunCompleted?: boolean | undefined;
  runJobExclusive?: (<T>(job: () => Promise<T>) => Promise<T>) | undefined;
}

export interface SandboxRunProgressEvent {
  phase:
    | "creating_base_snapshot"
    | "running_trajectory"
    | "running_turn"
    | "running_test"
    | "writing_result"
    | "completed"
    | "failed";
  message: string;
  trajectoryId?: string | undefined;
  policy?: SandboxPolicy | undefined;
  model?: ModelRef | undefined;
  turnIndex?: number | undefined;
  artifactDir?: string | undefined;
  testArtifactDir?: string | undefined;
  testCommand?: string | undefined;
  setupProgressPath?: string | undefined;
  baseSnapshotPhase?: BaseSnapshotProgressPhase | undefined;
  baseSnapshotEventType?: BaseSnapshotProgressEventType | undefined;
  elapsedMs?: number | undefined;
  phaseElapsedMs?: number | undefined;
  commandIndex?: number | undefined;
  commandCount?: number | undefined;
  commandSummary?: string | undefined;
  exitCode?: number | null | undefined;
  stdoutSnippet?: string | undefined;
  stderrSnippet?: string | undefined;
  staleWarningMs?: number | undefined;
}

export interface SandboxBaselineResult {
  runId: string;
  rootSnapshotId: string;
  rootSnapshotCache: SandboxRootSnapshotCacheResult;
  turnsPath: string;
  trajectoriesPath: string;
  baseSnapshotProgressPath?: string | undefined;
  status: SandboxTrajectoryStatus;
  testsPassed?: boolean | undefined;
  turnCount: number;
  modelCallCount: number;
}

export interface SandboxForkResult {
  runId: string;
  rootSnapshotId: string;
  turnsPath: string;
  trajectoriesPath: string;
  decisionsPath: string;
  forkSamplePct: number;
  sampledTurnCount: number;
  plannedForkCount: number;
  reusedForkCount: number;
  executedForkCount: number;
  modelCallCount: number;
  pathCount: number;
  decisionCount: number;
  usableDecisionCount: number;
}

export interface SandboxNodeState {
  schemaVersion: 1;
  kind: "sandbox_node_state";
  task: TaskRef;
  depth: number;
  messages: AgentMessage[];
  createdAt: string;
  instructions: string;
}

export type SandboxPolicy = "baseline" | "suffix_owner";
export type SandboxTrajectoryStatus = "completed" | "max_turns" | "model_error" | "turn_error" | "test_error";

export interface SandboxRoutingToolSpec {
  name: string;
  description?: string | undefined;
  parametersSchema?: unknown;
}

export interface SandboxRoutingInput {
  systemPrompt: string;
  messages: AgentMessage[];
  availableTools: SandboxRoutingToolSpec[];
}

export interface SandboxTokenUsage {
  input: number;
  output: number;
  cacheRead: number;
  cacheWrite: number;
  cacheWrite1h?: number | undefined;
  totalTokens: number;
  cost: {
    input: number;
    output: number;
    cacheRead: number;
    cacheWrite: number;
    total: number;
  };
}

export type SandboxModelCallStatusKind =
  | "retryable_model_provider_error_retried"
  | "retryable_model_provider_error_exhausted"
  | "non_retryable_model_error";

export interface SandboxModelCallStatus {
  status: SandboxModelCallStatusKind;
  attempts: number;
  maxAttempts: number;
  artifactPath: string;
  message?: string | undefined;
}

export interface SandboxTurnRecord {
  schemaVersion: 1;
  kind: "sandbox_turn";
  runId: string;
  task: TaskRef;
  trajectoryId: string;
  policy: SandboxPolicy;
  turnIndex: number;
  depth: number;
  parentSnapshotId: string;
  snapshotId: string;
  model: ModelRef;
  thinkingLevel?: SandboxThinkingLevel | undefined;
  terminal: boolean;
  stopReason?: string | undefined;
  toolCallCount: number;
  toolErrorCount: number;
  usage?: SandboxTokenUsage | undefined;
  modelCallStatus?: SandboxModelCallStatus | undefined;
  durationMs: number;
  artifactDir: string;
  eventsPath: string;
  tracePath: string;
  substitutionTurnIndex?: number | undefined;
  substitutionModel?: ModelRef | undefined;
}

export interface SandboxTrajectoryRecord {
  schemaVersion: 1;
  kind: "sandbox_trajectory";
  runId: string;
  task: TaskRef;
  trajectoryId: string;
  policy: SandboxPolicy;
  status: SandboxTrajectoryStatus;
  startSnapshotId: string;
  finalSnapshotId: string;
  turns: number;
  modelCalls: number;
  bestModel: ModelRef;
  substitutionTurnIndex?: number | undefined;
  substitutionModel?: ModelRef | undefined;
  testsPassed?: boolean | undefined;
  testExitCode?: number | null | undefined;
  testArtifactDir?: string | undefined;
  durationMs: number;
}

export type SandboxRoutingLabelStatus = "usable" | "all_failed" | "incomplete";
export type SandboxRoutingPreferenceRule = "first_passing_model_order";

export interface SandboxDecisionLabel {
  labelStatus: SandboxRoutingLabelStatus;
  passingModels: ModelRef[];
  failingModels: ModelRef[];
  preferredModel?: ModelRef | undefined;
  preferenceRule?: SandboxRoutingPreferenceRule | undefined;
}

export interface SandboxDecisionCandidate {
  model: ModelRef;
  pathId: string;
}

export interface SandboxDecisionRecord {
  schemaVersion: 1;
  kind: "router_decision";
  decisionId: string;
  taskId: string;
  pathId: "baseline";
  turn: number;
  contextPath: string;
  rolloutPolicy: "suffix_owner";
  candidates: SandboxDecisionCandidate[];
  label: SandboxDecisionLabel;
}

export interface SandboxDecisionPathOutcome {
  status?: SandboxTrajectoryStatus | string | undefined;
  test?: {
    passed?: boolean | undefined;
    exitCode?: number | null | undefined;
  } | undefined;
}

export interface SandboxOneTurnResult {
  messages: AgentMessage[];
  events: AgentEvent[];
  assistantMessage: AgentMessage;
  terminal: boolean;
  stopReason?: string | undefined;
  toolCallCount: number;
  toolErrorCount: number;
  usage?: SandboxTokenUsage | undefined;
  hadModelError: boolean;
  hadToolError: boolean;
  trace: PiAgentTurnTrace;
}

export interface SandboxTestResult {
  passed: boolean;
  exitCode: number | null;
  stdout: string;
  stderr: string;
  durationMs: number;
}

export interface PiAgentToolTrace {
  toolCallId: string;
  toolName: string;
  args?: unknown;
  result?: unknown;
  isError?: boolean | undefined;
}

export interface PiAgentTurnTrace {
  schemaVersion: 1;
  kind: "pi_agent_core_turn_trace";
  model: ModelRef;
  thinkingLevel?: SandboxThinkingLevel | undefined;
  startedAt: string;
  durationMs: number;
  input: SandboxRoutingInput;
  messagesAfterTurn: AgentMessage[];
  assistantMessage: AgentMessage;
  usage?: SandboxTokenUsage | undefined;
  stopReason?: string | undefined;
  terminal: boolean;
  toolCallCount: number;
  toolErrorCount: number;
  hadModelError: boolean;
  hadToolError: boolean;
  toolCalls: PiAgentToolTrace[];
  eventCount: number;
}
