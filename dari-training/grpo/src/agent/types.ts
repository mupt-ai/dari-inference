import type { AgentEvent, AgentMessage } from "@earendil-works/pi-agent-core";
import type {
  BaseSnapshotProgressEventType,
  BaseSnapshotProgressPhase,
  SnapshotSandboxManager,
} from "../sandbox/runtime.js";
import type {
  SandboxConfig,
  SandboxRootSnapshotCacheOptions,
  SandboxRootSnapshotCacheResult,
  SandboxTestFile,
} from "../sandbox/types.js";
import type { SandboxThinkingLevel } from "./thinking.js";
import type { McpServer } from "../sandbox/mcpTools.js";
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
  // The agent's system prompt; DEFAULT_AGENT_INSTRUCTIONS when absent.
  instructions?: string | undefined;
  // Local files uploaded to the sandbox workdir; absent when the image
  // already holds the task's files.
  workingDir?: string | undefined;
  outDir: string;
  sandbox: SandboxConfig;
  setupCommands?: string[] | undefined;
  setupMetadata?: JsonObject | undefined;
  uploadExcludes?: string[] | undefined;
  // Run in every sandbox restored from a snapshot, before the agent or the
  // verifier uses it: snapshots keep files, not processes, so services the
  // task needs are started again here.
  startCommands?: string[] | undefined;
  // The agent's tools act as this user; root when absent.
  agentUser?: string | undefined;
  // MCP servers inside the sandbox whose tools the agent also gets.
  mcpServers?: McpServer[] | undefined;
  // How the final snapshot is graded: a test command (with files written
  // first), or a verifier that owns the whole flow.
  testCommand?: string | undefined;
  testFiles?: SandboxTestFile[] | undefined;
  verify?: SandboxVerifier | undefined;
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

/**
 * Grades a trajectory's final snapshot end to end. Throwing marks the path
 * test_error, like a failed test command.
 */
export type SandboxVerifier = (args: {
  manager: SnapshotSandboxManager;
  snapshotId: string;
  operationTimeoutMs: number | undefined;
  // The agent's last message, for verifiers that grade the answer itself.
  finalMessage: string | undefined;
}) => Promise<SandboxTestResult>;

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

export interface SandboxNodeState {
  schemaVersion: 1;
  kind: "sandbox_node_state";
  task: TaskRef;
  depth: number;
  messages: AgentMessage[];
  createdAt: string;
  instructions: string;
}

export type SandboxPolicy = "grpo";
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
  testsPassed?: boolean | undefined;
  // Graded score in [0, 1]; absent means testsPassed's 0 or 1.
  testScore?: number | undefined;
  testExitCode?: number | null | undefined;
  testArtifactDir?: string | undefined;
  durationMs: number;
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
  // Graded score in [0, 1] from verifiers with partial credit; absent means
  // passed's 0 or 1.
  score?: number | undefined;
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
