import { join } from "node:path";
import {
  DEFAULT_AGENT_INSTRUCTIONS,
  DEFAULT_FORK_SAMPLE_PCT,
  DEFAULT_FORK_SANDBOX_CONCURRENCY,
  MAX_FORK_SANDBOX_CONCURRENCY,
} from "./defaults.js";
import { DEFAULT_SANDBOX_OPERATION_TIMEOUT_MS, DEFAULT_UPLOAD_EXCLUDES } from "../sandbox/defaults.js";
import { resolveUploadExcludes } from "../sandbox/uploadExcludes.js";
import { normalizeTimeoutMs } from "../sandbox/timeouts.js";
import { hashJson } from "../utils/hash.js";
import { nowIso } from "../utils/time.js";
import { writeJson } from "../storage/jsonl.js";
import { formatModelRef } from "../models/modelRegistry.js";
import type { ModelRef } from "../types.js";
import type { SandboxPolicy, SandboxRunOptions } from "./types.js";
import type { RunTrajectoryOptions, RunTrajectoryResult } from "./trajectoryTypes.js";
import { emitProgress } from "./progress.js";
import { writeRunArtifact, type TreeSearchArtifacts } from "./treeArtifacts.js";
import type { TreeSearchSandboxManager } from "../sandbox/runtime.js";
import { runTrajectory } from "./trajectoryRunner.js";
import { TRAJECTORY_RESUME_FILE, type TrajectoryResumeDecision, type TrajectoryResumePlan } from "./trajectoryResume.js";

export interface SandboxCollectRuntime {
  manager: TreeSearchSandboxManager;
  closeManager?: boolean | undefined;
}

export interface SandboxRunKeys {
  rootInputHash: string;
  baseSnapshotInputHash: string;
  verifierHash: string;
  resumeKey: string;
  uploadExcludes: string[];
}

export function normalizeForkSandboxConcurrency(value: number | undefined): number {
  const concurrency = value ?? DEFAULT_FORK_SANDBOX_CONCURRENCY;
  if (!Number.isInteger(concurrency) || concurrency <= 0) throw new Error("--sandbox-concurrency must be a positive integer");
  if (concurrency > MAX_FORK_SANDBOX_CONCURRENCY) {
    throw new Error(`--sandbox-concurrency must be at most ${MAX_FORK_SANDBOX_CONCURRENCY}`);
  }
  return concurrency;
}

export function normalizeForkSamplePct(value: number | undefined): number {
  const pct = value ?? DEFAULT_FORK_SAMPLE_PCT;
  if (!Number.isFinite(pct) || pct < 0 || pct > 100) throw new Error("--fork-sample-pct must be between 0 and 100");
  return pct;
}

export function normalizeRunOptions<T extends SandboxRunOptions>(options: T): T {
  const sandboxConfig = { ...options.sandbox, snapshotTtlMs: options.sandbox.snapshotTtlMs ?? null };
  const sandboxOperationTimeoutMs = normalizeTimeoutMs(
    options.sandboxOperationTimeoutMs ?? DEFAULT_SANDBOX_OPERATION_TIMEOUT_MS,
    "sandbox-operation-timeout-ms",
  );
  return { ...options, sandbox: sandboxConfig, sandboxOperationTimeoutMs };
}

export function computeRunKeys(options: SandboxRunOptions, bestModel: ModelRef): SandboxRunKeys {
  const uploadExcludes = resolveUploadExcludes(options.uploadExcludes ?? DEFAULT_UPLOAD_EXCLUDES);
  const rootInputHash = hashJson({ task: options.task, message: options.message, instructions: DEFAULT_AGENT_INSTRUCTIONS });
  const baseSnapshotInputHash = hashJson({
    workingDir: options.workingDir,
    setupCommands: options.setupCommands ?? [],
    setupMetadata: options.setupMetadata ?? null,
    uploadExcludes,
    rootSnapshotCache:
      options.rootSnapshotCache === undefined
        ? null
        : {
            key: options.rootSnapshotCache.key,
            keyDetails: options.rootSnapshotCache.keyDetails,
          },
  });
  const verifierHash = hashJson({ command: options.testCommand, files: options.testFiles ?? [] });
  const resumeKey = hashJson({
    task: options.task,
    runtime: options.sandbox,
    baselineModel: bestModel,
    rootInputHash,
    baseSnapshotInputHash,
    verifierHash,
  });
  return { rootInputHash, baseSnapshotInputHash, verifierHash, resumeKey, uploadExcludes };
}

export async function writeRunMetadata(options: {
  run: SandboxRunOptions;
  artifacts: Pick<TreeSearchArtifacts, "runPath">;
  runId: string;
  bestModel: ModelRef;
  keys: SandboxRunKeys;
  sandboxOperationTimeoutMs: number;
}): Promise<void> {
  await writeRunArtifact(options.artifacts, {
    schemaVersion: 1,
    kind: "run_manifest",
    runId: options.runId,
    createdAt: nowIso(),
    task: options.run.task,
    runtime: options.run.sandbox,
    baselineModel: options.bestModel,
    search: {
      maxTurns: options.run.maxTurns,
    },
    root: {
      inputHash: options.keys.rootInputHash,
    },
    verifier: {
      hash: options.keys.verifierHash,
    },
    resumeKey: options.keys.resumeKey,
    timeouts: {
      modelMs: options.run.modelTimeoutMs ?? null,
      toolMs: options.run.toolTimeoutMs ?? null,
      verifierMs: options.run.testTimeoutMs ?? null,
      sandboxOperationMs: options.sandboxOperationTimeoutMs,
    },
    rootSnapshotCache: {
      enabled: options.run.rootSnapshotCache !== undefined,
      key: options.run.rootSnapshotCache?.key,
    },
    artifactLayout: {
      localRoot: ".",
      contextPathTemplate: "contexts/<path-id>/turn-<nnn>.json.gz",
      turnsFile: "turns.jsonl",
      pathsFile: "paths.jsonl",
      decisionsFile: "decisions.jsonl",
      contextReferenceFields: ["contextPath", "contextArtifactPath"],
    },
  });
}

export async function runTrajectoryWithProgress(run: SandboxRunOptions, runOptions: RunTrajectoryOptions): Promise<RunTrajectoryResult> {
  const firstModel = runOptions.modelForTurn(runOptions.start.depth);
  await emitProgress(run, {
    phase: "running_trajectory",
    message: `running ${runOptions.trajectoryId} with ${formatModelRef(firstModel)}`,
    trajectoryId: runOptions.trajectoryId,
    policy: runOptions.policy,
    model: firstModel,
    turnIndex: runOptions.substitutionTurnIndex,
  });
  return await runTrajectory(runOptions);
}

export async function emitResumeDecisionProgress(
  run: SandboxRunOptions,
  policy: SandboxPolicy,
  model: ModelRef,
  plan: TrajectoryResumePlan,
): Promise<void> {
  const decision = plan.decision;
  if (decision.action === "run_missing_trajectory") return;
  await emitProgress(run, {
    phase: "running_trajectory",
    message: `${decision.action}: ${decision.trajectoryId} - ${decision.reason}`,
    trajectoryId: decision.trajectoryId,
    policy,
    model,
    turnIndex: decision.startDepth,
    artifactDir: run.outDir,
  });
}

export function retainedCorruptTrajectoryResult(
  run: SandboxRunOptions,
  runOptions: RunTrajectoryOptions,
  plan: TrajectoryResumePlan,
): RunTrajectoryResult {
  const prefixSteps = plan.prefixSteps ?? plan.existing?.steps ?? [];
  const latestStep = prefixSteps.at(-1);
  const existingRecord = plan.existing?.record;
  const turns = existingRecord?.turns ?? prefixSteps.length;
  const modelCalls = existingRecord?.modelCalls ?? prefixSteps.reduce((total, step) => total + (step.turn.modelCallStatus?.attempts ?? 1), 0);
  return {
    record: {
      schemaVersion: 1,
      kind: "sandbox_trajectory",
      runId: runOptions.runId,
      task: run.task,
      trajectoryId: runOptions.trajectoryId,
      policy: runOptions.policy,
      status: existingRecord?.status ?? "turn_error",
      startSnapshotId: existingRecord?.startSnapshotId ?? runOptions.start.snapshotId,
      finalSnapshotId: existingRecord?.finalSnapshotId ?? latestStep?.turn.snapshotId ?? runOptions.start.snapshotId,
      turns,
      modelCalls,
      bestModel: runOptions.bestModel,
      substitutionTurnIndex: runOptions.substitutionTurnIndex,
      substitutionModel: runOptions.substitutionModel,
      durationMs: existingRecord?.durationMs ?? 0,
    },
    preTurnSnapshots: prefixSteps.map((step) => ({ snapshotId: step.turn.parentSnapshotId, depth: step.turn.turnIndex })),
    steps: prefixSteps,
    turnCount: turns,
  };
}

export async function writeResumeDecisions(
  artifacts: Pick<TreeSearchArtifacts, "debugDir">,
  decisions: TrajectoryResumeDecision[],
): Promise<void> {
  await writeJson(join(artifacts.debugDir, TRAJECTORY_RESUME_FILE), {
    schemaVersion: 1,
    kind: "path_resume_decisions",
    decisions,
  });
}
