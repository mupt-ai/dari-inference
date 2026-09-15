import { join } from "node:path";

import { isHarborRow } from "../../adapters/harbor/harbor_rows.js";
import { prepareHarborTask } from "../../adapters/harbor/harbor_tasks.js";
import {
  DEFAULT_SWEBENCH_MODEL_TIMEOUT_MS,
  DEFAULT_SWEBENCH_SNAPSHOT_TTL_MS,
  DEFAULT_SWEBENCH_TEST_TIMEOUT_MS,
  DEFAULT_SWEBENCH_TOOL_TIMEOUT_MS,
} from "../../adapters/swebench/defaults.js";
import { OFFICIAL_SWEBENCH_INSTANCE_WORKDIR } from "../../adapters/swebench/swebench_setup.js";
import { requiredRowString } from "../../adapters/swebench/swebench_rows.js";
import { readCompletedGroup } from "../../orchestration/groupArtifacts.js";
import { runGrpoTaskGroup } from "../../orchestration/groupRunner.js";
import type {
  GrpoGroupResult,
  RunGrpoTaskGroupOptions,
} from "../../orchestration/groupTypes.js";
import type { GrpoPolicyClient } from "../../orchestration/policyClient.js";
import { ModalSandboxManager } from "../../modal/ModalSandboxManager.js";
import { DEFAULT_MODAL_APP } from "../../modal/defaults.js";
import type { ModalSandboxConfig } from "../../modal/types.js";
import type { ProductionRoutingExperiment } from "../../routing/productionRouting.js";
import {
  DEFAULT_BASE_SNAPSHOT_HEARTBEAT_INTERVAL_MS,
  DEFAULT_BASE_SNAPSHOT_STALE_WARNING_MS,
  DEFAULT_SANDBOX_OPERATION_TIMEOUT_MS,
  DEFAULT_SANDBOX_SESSION_TIMEOUT_MS,
  DEFAULT_UPLOAD_EXCLUDES,
} from "../../sandbox/defaults.js";
import { resolveUploadExcludes } from "../../sandbox/uploadExcludes.js";
import {
  appendJsonl,
  pathExists,
  readJson,
  writeTextAtomically,
} from "../../storage/json.js";
import { nowIso } from "../../utils/time.js";
import type { ProgressLogger } from "../../utils/progressLogger.js";
import { swebenchSnapshotCachePath } from "./flags.js";
import type { RunGrpoOptions } from "./run-options.js";
import {
  assertEvaluationPolicyVersion,
  rowTaskKey,
  taskGroupId,
  type GrpoRunState,
} from "./run-state.js";
import {
  prepareSwebenchTask,
  type PreparedSwebenchTask,
} from "./task-runner.js";

const OFFICIAL_SWEBENCH_PER_TASK_IMAGE = "official-swebench-image-per-task";
const SWEBENCH_UPLOAD_EXCLUDES = [".git", "*/.git"];

export interface GrpoRunSummary {
  schemaVersion: 1;
  kind: "swebench_grpo_run_summary";
  mode: "train" | "evaluation";
  runId: string;
  status: "running" | "completed" | "budget_exhausted" | "failed";
  completedTaskCount: number;
  selectedTaskCount: number;
  totalProviderCostUsd: number;
  budgetUsd: number;
  budgetScope: "model_provider_cost";
  agentStepPenaltyWeight: number;
  agentStepPenaltyBasis: "extra_model_calls";
  thinkingTokenPenaltyWeight: number;
  preferenceBonusWeight: number;
  lastPolicyVersion: number;
  groups: GrpoGroupResult[];
  error?: string | undefined;
  updatedAt: string;
}

export async function runTaskGroups(args: {
  options: RunGrpoOptions;
  state: GrpoRunState;
  experiment: ProductionRoutingExperiment;
  // Per-candidate-set experiments; groups fall back to `experiment` when their
  // row carries no set key.
  experimentsBySet?: ReadonlyMap<string, ProductionRoutingExperiment> | undefined;
  // Per-set (or single-resolve) router imputation flags for coverage audits.
  imputationBySet?: ReadonlyMap<string, boolean> | undefined;
  imputeEvalScores?: boolean | undefined;
  policyClient: GrpoPolicyClient;
  logger: ProgressLogger;
  groups: GrpoGroupResult[];
}): Promise<GrpoRunSummary> {
  const { options, state, groups } = args;
  const statusPath = join(options.outDir, "status.jsonl");
  const uploadExcludes = resolveUploadExcludes([
    ...DEFAULT_UPLOAD_EXCLUDES,
    ...SWEBENCH_UPLOAD_EXCLUDES,
  ]);
  args.logger.update({ taskTotal: state.rows.length, completed: 0, failed: 0, skipped: 0 });

  for (const [index, row] of state.rows.entries()) {
    const taskId = rowTaskKey(row);
    const groupId = taskGroupId(options.runId, index);
    const groupOutDir = join(options.outDir, "tasks", taskId, "grpo");
    const existing = await readCompletedGroup(groupOutDir, groupId);

    if (existing !== undefined) {
      assertEvaluationGroupVersion(options, state, existing);
      groups.push(existing);
      await writeRunSummary(
        options.outDir,
        createRunSummary(options, state.rows.length, groups, "running"),
      );
      args.logger.update({ completed: groups.length, lastEvent: `resumed ${taskId}` });
      continue;
    }
    if (options.mode === "evaluation") {
      await assertEvaluationPolicyVersion(args.policyClient, state.policyAtLaunch.policyVersion);
    }
    if (budgetWouldBeExceeded(groups, options.budgetUsd)) {
      return await stopForBudget(options, state.rows.length, groups, statusPath, taskId, index);
    }

    const group = await runTaskGroup({
      ...args,
      experiment: experimentForRow(row, args),
      imputeEvalScores: imputationForRow(row, args),
      row,
      index,
      taskId,
      groupId,
      groupOutDir,
      statusPath,
      uploadExcludes,
    });
    assertEvaluationGroupVersion(options, state, group);
    groups.push(group);
    await recordCompletedGroup(options, groups, group, taskId, groupId, index, statusPath);
    args.logger.update({
      completed: groups.length,
      phase: "group completed",
      lastEvent: `${taskId}: $${group.totalCostUsd.toFixed(2)}, policy v${group.nextPolicyVersion}`,
    });
    if (options.stopAfterTaskCount !== undefined && groups.length >= options.stopAfterTaskCount) {
      return await stopAfterTaskGate(options, state.rows.length, groups, statusPath, taskId, index);
    }
  }

  return createRunSummary(options, state.rows.length, groups, "completed");
}

function imputationForRow(
  row: GrpoRunState["rows"][number],
  args: {
    imputeEvalScores?: boolean | undefined;
    imputationBySet?: ReadonlyMap<string, boolean> | undefined;
  },
): boolean {
  const setKey = row["_candidate_set"];
  if (typeof setKey === "string" && setKey.length > 0) {
    return args.imputationBySet?.get(setKey) ?? false;
  }
  return args.imputeEvalScores ?? false;
}

function experimentForRow(
  row: GrpoRunState["rows"][number],
  args: {
    experiment: ProductionRoutingExperiment;
    experimentsBySet?: ReadonlyMap<string, ProductionRoutingExperiment> | undefined;
  },
): ProductionRoutingExperiment {
  const setKey = row["_candidate_set"];
  if (typeof setKey !== "string" || setKey.length === 0) return args.experiment;
  const experiment = args.experimentsBySet?.get(setKey);
  if (experiment === undefined) {
    throw new Error(`No candidate-set experiment loaded for ${setKey}`);
  }
  return experiment;
}

async function runTaskGroup(args: {
  options: RunGrpoOptions;
  state: GrpoRunState;
  experiment: ProductionRoutingExperiment;
  imputeEvalScores?: boolean | undefined;
  policyClient: GrpoPolicyClient;
  logger: ProgressLogger;
  row: GrpoRunState["rows"][number];
  index: number;
  taskId: string;
  groupId: string;
  groupOutDir: string;
  statusPath: string;
  uploadExcludes: string[];
}): Promise<GrpoGroupResult> {
  args.logger.update({
    taskIndex: args.index,
    currentTask: args.taskId,
    phase: "preparing task",
    lastEvent: `preparing ${args.taskId}`,
  });
  await appendJsonl(args.statusPath, {
    event: (await pathExists(args.groupOutDir)) ? "group_resuming" : "group_started",
    groupId: args.groupId,
    taskId: args.taskId,
    index: args.index,
    createdAt: nowIso(),
  });

  const prepared = await prepareTaskEnvironment(args);
  const manager = new ModalSandboxManager(prepared.modal, {
    operationTimeoutMs: DEFAULT_SANDBOX_OPERATION_TIMEOUT_MS,
  });
  try {
    return await runGroupWithContinuation(createGroupOptions(args, prepared, manager), args);
  } finally {
    await manager.close();
  }
}

function createGroupOptions(
  args: {
    options: RunGrpoOptions;
    state: GrpoRunState;
    experiment: ProductionRoutingExperiment;
    imputeEvalScores?: boolean | undefined;
    policyClient: GrpoPolicyClient;
    logger: ProgressLogger;
    index: number;
    taskId: string;
    groupId: string;
    groupOutDir: string;
    uploadExcludes: string[];
  },
  prepared: PreparedSwebenchTask,
  manager: ModalSandboxManager,
): RunGrpoTaskGroupOptions {
  const evalPermutation = args.state.evalPermutations[args.index];
  if (evalPermutation === undefined) {
    throw new Error(`Missing eval permutation for task index ${args.index}`);
  }
  return {
    groupId: args.groupId,
    outDir: args.groupOutDir,
    manager,
    experiment: args.experiment,
    ...(args.imputeEvalScores === undefined ? {} : { imputeEvalScores: args.imputeEvalScores }),
    evalPermutation,
    policyClient: args.policyClient,
    trajectoryCount: args.options.trajectoryCount,
    trajectoryConcurrency: args.options.trajectoryConcurrency,
    updatePolicy: args.options.mode === "train",
    agentStepPenaltyWeight: args.options.agentStepPenaltyWeight,
    thinkingTokenPenaltyWeight: args.options.thinkingTokenPenaltyWeight,
    preferenceBonusWeight: args.options.preferenceBonusWeight,
    preferredModels: args.options.preferredModels,
    evalScoreFormat: args.options.evalScoreFormat,
    ...(args.options.routerHistoryCharBudget === undefined
      ? {}
      : { routerHistoryCharBudget: args.options.routerHistoryCharBudget }),
    ...(args.options.leaseTurns.length === 0
      ? {}
      : {
          leaseTurns: args.options.leaseTurns,
          decisionTurnLag: args.options.decisionTurnLag,
        }),
    run: {
      task: prepared.bundle.task,
      message: prepared.bundle.prompt,
      workingDir: prepared.bundle.repoDir,
      outDir: args.groupOutDir,
      sandbox: prepared.modal,
      setupCommands: prepared.setupCommands,
      uploadExcludes: args.uploadExcludes,
      testCommand: prepared.bundle.testCommand,
      testFiles: prepared.bundle.testFiles,
      maxTurns: args.options.maxTurns,
      modelTimeoutMs: DEFAULT_SWEBENCH_MODEL_TIMEOUT_MS,
      toolTimeoutMs: DEFAULT_SWEBENCH_TOOL_TIMEOUT_MS,
      testTimeoutMs: prepared.testTimeoutMs ?? DEFAULT_SWEBENCH_TEST_TIMEOUT_MS,
      sandboxOperationTimeoutMs: DEFAULT_SANDBOX_OPERATION_TIMEOUT_MS,
      setupHeartbeatIntervalMs: DEFAULT_BASE_SNAPSHOT_HEARTBEAT_INTERVAL_MS,
      setupStaleWarningMs: DEFAULT_BASE_SNAPSHOT_STALE_WARNING_MS,
      runId: args.groupId,
      rootSnapshotCache: prepared.rootSnapshotCache,
      resumeFromExisting: true,
      gradeTest: prepared.gradeTest,
      onProgress: async (event) => {
        args.logger.update({
          phase: event.phase,
          lastEvent: event.message,
          currentTask: args.taskId,
        });
      },
    },
  };
}

async function prepareTaskEnvironment(args: {
  row: GrpoRunState["rows"][number];
  index: number;
  options: RunGrpoOptions;
  uploadExcludes: string[];
  statusPath: string;
  logger: ProgressLogger;
}) {
  if (isHarborRow(args.row)) {
    return await prepareHarborTask({
      row: args.row,
      outDir: args.options.outDir,
      uploadExcludes: args.uploadExcludes,
      logger: args.logger,
      appendStatus: async (record) => await appendJsonl(args.statusPath, record),
    });
  }
  const modal: ModalSandboxConfig = {
    appName: DEFAULT_MODAL_APP,
    baseImage: OFFICIAL_SWEBENCH_PER_TASK_IMAGE,
    timeoutMs: DEFAULT_SANDBOX_SESSION_TIMEOUT_MS,
    workdir: OFFICIAL_SWEBENCH_INSTANCE_WORKDIR,
    snapshotTtlMs: DEFAULT_SWEBENCH_SNAPSHOT_TTL_MS,
  };
  return await prepareSwebenchTask({
    row: args.row,
    index: args.index,
    outDir: args.options.outDir,
    modal,
    uploadExcludes: args.uploadExcludes,
    snapshotCachePath: swebenchSnapshotCachePath(args.options.outDir),
    appendStatus: async (record) => await appendJsonl(args.statusPath, record),
    logger: args.logger,
  });
}

async function runGroupWithContinuation(
  groupOptions: Parameters<typeof runGrpoTaskGroup>[0],
  args: {
    options: RunGrpoOptions;
    groupOutDir: string;
    groupId: string;
    taskId: string;
    index: number;
    statusPath: string;
    logger: ProgressLogger;
  },
): Promise<GrpoGroupResult> {
  let completedTurns = await groupCompletedTurns(
    args.groupOutDir,
    args.options.trajectoryCount,
  );
  const continuationLimit = args.options.maxTurns * args.options.trajectoryCount;
  for (let attempt = 0; ; attempt += 1) {
    try {
      return await runGrpoTaskGroup(groupOptions);
    } catch (error) {
      if (!isIncompleteTrajectoryError(error) || attempt >= continuationLimit) throw error;
      const nextCompletedTurns = await groupCompletedTurns(
        args.groupOutDir,
        args.options.trajectoryCount,
      );
      if (nextCompletedTurns <= completedTurns) throw error;
      completedTurns = nextCompletedTurns;
      await appendJsonl(args.statusPath, {
        event: "group_trajectory_continuing",
        groupId: args.groupId,
        taskId: args.taskId,
        index: args.index,
        continuationAttempt: attempt + 1,
        completedTurns,
        reason: error.message,
        createdAt: nowIso(),
      });
      args.logger.update({
        phase: "continuing trajectory",
        lastEvent: `${args.taskId}: continuing after incomplete model turn`,
      });
    }
  }
}

function assertEvaluationGroupVersion(
  options: RunGrpoOptions,
  state: GrpoRunState,
  group: GrpoGroupResult,
): void {
  if (options.mode !== "evaluation") return;
  const expected = state.policyAtLaunch.policyVersion;
  if (group.policyVersion !== expected || group.nextPolicyVersion !== expected) {
    throw new Error(
      `GRPO evaluation expected fixed policy v${expected}, ` +
        `got v${group.policyVersion} -> v${group.nextPolicyVersion}`,
    );
  }
}

async function recordCompletedGroup(
  options: RunGrpoOptions,
  groups: GrpoGroupResult[],
  group: GrpoGroupResult,
  taskId: string,
  groupId: string,
  index: number,
  statusPath: string,
): Promise<void> {
  await appendJsonl(statusPath, {
    event: "group_completed",
    groupId,
    taskId,
    index,
    costUsd: group.totalCostUsd,
    policyVersion: group.nextPolicyVersion,
    createdAt: nowIso(),
  });
  await writeRunSummary(
    options.outDir,
    createRunSummary(options, options.totalTaskCount, groups, "running"),
  );
}

async function stopForBudget(
  options: RunGrpoOptions,
  selectedTaskCount: number,
  groups: GrpoGroupResult[],
  statusPath: string,
  taskId: string,
  index: number,
): Promise<GrpoRunSummary> {
  const summary = createRunSummary(
    options,
    selectedTaskCount,
    groups,
    "budget_exhausted",
  );
  await writeRunSummary(options.outDir, summary);
  await appendJsonl(statusPath, {
    event: "budget_guard_stopped_before_group",
    taskId,
    index,
    spentUsd: summary.totalProviderCostUsd,
    budgetUsd: options.budgetUsd,
    projectedNextGroupUsd: maximumObservedGroupCost(groups),
    createdAt: nowIso(),
  });
  return summary;
}

async function stopAfterTaskGate(
  options: RunGrpoOptions,
  selectedTaskCount: number,
  groups: GrpoGroupResult[],
  statusPath: string,
  taskId: string,
  index: number,
): Promise<GrpoRunSummary> {
  const summary = createRunSummary(
    options,
    selectedTaskCount,
    groups,
    "running",
  );
  await writeRunSummary(options.outDir, summary);
  await appendJsonl(statusPath, {
    event: "task_count_gate_stopped_after_group",
    taskId,
    index,
    completedTaskCount: groups.length,
    stopAfterTaskCount: options.stopAfterTaskCount,
    totalProviderCostUsd: summary.totalProviderCostUsd,
    budgetUsd: options.budgetUsd,
    createdAt: nowIso(),
  });
  return summary;
}

function budgetWouldBeExceeded(groups: GrpoGroupResult[], budgetUsd: number): boolean {
  if (groups.length === 0) return false;
  const spent = groups.reduce((total, group) => total + group.totalCostUsd, 0);
  return spent + maximumObservedGroupCost(groups) > budgetUsd;
}

function maximumObservedGroupCost(groups: GrpoGroupResult[]): number {
  return Math.max(0, ...groups.map((group) => group.totalCostUsd));
}

export function createRunSummary(
  options: RunGrpoOptions,
  selectedTaskCount: number,
  groups: GrpoGroupResult[],
  status: GrpoRunSummary["status"],
  error?: string,
): GrpoRunSummary {
  return {
    schemaVersion: 1,
    kind: "swebench_grpo_run_summary",
    mode: options.mode,
    runId: options.runId,
    status,
    completedTaskCount: groups.length,
    selectedTaskCount,
    totalProviderCostUsd: groups.reduce((total, group) => total + group.totalCostUsd, 0),
    budgetUsd: options.budgetUsd,
    budgetScope: "model_provider_cost",
    agentStepPenaltyWeight: options.agentStepPenaltyWeight,
    agentStepPenaltyBasis: "extra_model_calls",
    thinkingTokenPenaltyWeight: options.thinkingTokenPenaltyWeight,
    preferenceBonusWeight: options.preferenceBonusWeight,
    lastPolicyVersion: groups.at(-1)?.nextPolicyVersion ?? 0,
    groups,
    ...(error === undefined ? {} : { error }),
    updatedAt: nowIso(),
  };
}

export async function writeRunSummary(
  outDir: string,
  summary: GrpoRunSummary,
): Promise<void> {
  await writeTextAtomically(
    join(outDir, "summary.json"),
    `${JSON.stringify(summary, null, 2)}\n`,
  );
}

async function groupCompletedTurns(outDir: string, trajectoryCount: number): Promise<number> {
  let total = 0;
  for (let index = 0; index < trajectoryCount; index += 1) {
    const path = join(
      outDir,
      "trajectory-results",
      `rollout-${String(index + 1).padStart(3, "0")}.json`,
    );
    if (!(await pathExists(path))) continue;
    const parsed = await readJson<unknown>(path);
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) continue;
    const record = (parsed as Record<string, unknown>)["record"];
    if (typeof record !== "object" || record === null || Array.isArray(record)) continue;
    const turns = (record as Record<string, unknown>)["turns"];
    if (typeof turns === "number" && Number.isSafeInteger(turns) && turns >= 0) total += turns;
  }
  return total;
}

function isIncompleteTrajectoryError(error: unknown): error is Error {
  return error instanceof Error &&
    /^GRPO trajectory rollout-\d+ has no trusted verifier outcome \((?:model_error|turn_error)\)$/.test(
      error.message,
    );
}
