// The run is a streaming scheduler. Up to config.concurrentGroups task groups
// roll out at once, a new one starting whenever a slot frees up. Every
// config.groupsPerUpdate finished groups become one policy update, which
// trains while rollouts continue on the current weights. Decisions sampled
// more than config.maxPolicyLag versions behind the policy being updated are
// dropped; the rest are corrected by the clipped importance ratio. Starting
// stops early only when another group could overrun the budget.
import { readdir } from "node:fs/promises";
import { join } from "node:path";

import {
  DEFAULT_SWEBENCH_MODEL_TIMEOUT_MS,
  DEFAULT_SWEBENCH_TEST_TIMEOUT_MS,
  DEFAULT_SWEBENCH_TOOL_TIMEOUT_MS,
} from "../adapters/swebench/defaults.js";
import { readCompletedGroup } from "../orchestration/groupArtifacts.js";
import { recoverGrpoPolicyUpdate } from "../orchestration/groupPolicyUpdate.js";
import { readUpdateDecisions, runGrpoTaskGroup } from "../orchestration/groupRunner.js";
import type { GrpoGroupResult, RunGrpoTaskGroupOptions } from "../orchestration/groupTypes.js";
import type { GrpoPolicyClient } from "../orchestration/policyClient.js";
import { RESULT_MANIFEST_FILE } from "../agent/trajectoryArtifacts.js";
import type { RunTrajectoryResult } from "../agent/trajectoryTypes.js";
import { E2BSandboxManager } from "../e2b/E2BSandboxManager.js";
import { ModalSandboxManager } from "../modal/ModalSandboxManager.js";
import type { ProductionRoutingExperiment } from "../routing/productionRouting.js";
import {
  DEFAULT_BASE_SNAPSHOT_HEARTBEAT_INTERVAL_MS,
  DEFAULT_BASE_SNAPSHOT_STALE_WARNING_MS,
  DEFAULT_SANDBOX_OPERATION_TIMEOUT_MS,
  DEFAULT_UPLOAD_EXCLUDES,
} from "../sandbox/defaults.js";
import type { TrajectoryRunManager } from "../sandbox/runtime.js";
import { resolveUploadExcludes } from "../sandbox/uploadExcludes.js";
import { appendJsonl, pathExists, readJson, writeJson, writeTextAtomically } from "../storage/json.js";
import { AsyncMutex } from "../utils/concurrency.js";
import type { ProgressLogger } from "../utils/progressLogger.js";
import { nowIso } from "../utils/time.js";
import { prepareTask, type PreparedTask } from "./environments.js";
import { scheduleGroups } from "./scheduler.js";
import {
  groupRefs,
  readUpdates,
  updateDir,
  updateId,
  type GroupRef,
  type RunOptions,
  type RunState,
  type TaskGroup,
  type UpdatePlan,
  type UpdateRecord,
} from "./runState.js";

export interface RunSummary {
  schemaVersion: 1;
  kind: "grpo_run_summary";
  mode: RunOptions["mode"];
  runId: string;
  status: "running" | "completed" | "budget_exhausted" | "failed";
  completedGroupCount: number;
  groupCount: number;
  passRate: number | null;
  totalProviderCostUsd: number;
  budgetUsd: number;
  policyVersion: number;
  updates: UpdateRecord[];
  groups: GrpoGroupResult[];
  error?: string | undefined;
  updatedAt: string;
}

interface Scheduler {
  args: RunArgs;
  statusPath: string;
  version: number;
  // Finished groups not yet consumed by an update, earliest-started first.
  pending: GroupRef[];
  nextUpdateNumber: number;
  // One lock per task: different tasks prepare in parallel, but epochs can run
  // the same task twice at once and preparation writes a per-task directory.
  preparation: Map<string, AsyncMutex>;
  uploadExcludes: string[];
}

interface RunArgs {
  options: RunOptions;
  state: RunState;
  experiment: ProductionRoutingExperiment;
  policyClient: GrpoPolicyClient;
  logger: ProgressLogger;
  groups: GrpoGroupResult[];
  updates: UpdateRecord[];
}

export async function runGroups(args: RunArgs): Promise<RunSummary> {
  const { options, state, groups, updates } = args;
  const { config } = options;
  const training = options.mode === "train";
  const statusPath = join(options.outDir, "status.jsonl");
  const refs = groupRefs(options, state);
  const recorded = await readUpdates(options.outDir, options.runId);
  updates.push(...recorded.completed);
  const consumed = new Set(
    [...recorded.completed, ...(recorded.inFlight === undefined ? [] : [recorded.inFlight])]
      .flatMap((update) => update.groupIds),
  );
  const scheduler: Scheduler = {
    args,
    statusPath,
    version: updates.at(-1)?.nextPolicyVersion ?? state.policyAtLaunch.policyVersion,
    pending: [],
    nextUpdateNumber: recorded.completed.length + 1,
    preparation: new Map(),
    uploadExcludes: resolveUploadExcludes([...DEFAULT_UPLOAD_EXCLUDES, ".git", "*/.git"]),
  };
  const remaining: GroupRef[] = [];
  const finished: Array<{ ref: GroupRef; result: GrpoGroupResult }> = [];
  for (const ref of refs) {
    const result = await readCompletedGroup(ref.outDir, ref.groupId);
    if (result === undefined) remaining.push(ref);
    else finished.push({ ref, result });
  }
  // Groups always start in ref order, so ref order is start order: pending
  // keeps it (updates take the earliest-started first), while the result list
  // stays in finish order.
  for (const { ref } of finished) {
    if (!consumed.has(ref.groupId)) scheduler.pending.push(ref);
  }
  finished.sort((left, right) => left.result.createdAt.localeCompare(right.result.createdAt));
  groups.push(...finished.map(({ result }) => result));
  args.logger.update({ taskTotal: refs.length, completed: groups.length, failed: 0, skipped: 0 });

  if (recorded.inFlight !== undefined) {
    await applyUpdate(scheduler, recorded.inFlight, scheduler.nextUpdateNumber);
    scheduler.nextUpdateNumber += 1;
  }

  const { stoppedEarly } = await scheduleGroups({
    queue: remaining,
    pending: scheduler.pending,
    concurrency: config.concurrentGroups,
    groupsPerUpdate: config.groupsPerUpdate,
    maxPolicyLag: config.maxPolicyLag,
    startedGroups: refs.length - remaining.length,
    completedUpdates: updates.length,
    updatesEnabled: training,
    canStart: async (running) => {
      if (!budgetWouldBeExceeded(groups, running + 1, config.budgetUsd)) return true;
      await appendJsonl(statusPath, {
        event: "budget_guard_stopped_starting_groups",
        spentUsd: totalCost(groups),
        budgetUsd: config.budgetUsd,
        createdAt: nowIso(),
      });
      return false;
    },
    runGroup: async (ref) => await runGroup(scheduler, ref),
    update: async (batch) => await planAndApplyUpdate(scheduler, batch),
  });
  return createRunSummary(
    options,
    state,
    groups,
    updates,
    scheduler.version,
    stoppedEarly ? "budget_exhausted" : "completed",
  );
}

async function runGroup(scheduler: Scheduler, ref: GroupRef): Promise<void> {
  const { args, statusPath } = scheduler;
  await appendJsonl(statusPath, {
    event: (await pathExists(ref.outDir)) ? "group_resuming" : "group_started",
    groupId: ref.groupId,
    taskKey: ref.group.taskKey,
    policyVersion: scheduler.version,
    createdAt: nowIso(),
  });
  const taskId = String(ref.group.row["instance_id"]);
  let lock = scheduler.preparation.get(taskId);
  if (lock === undefined) {
    lock = new AsyncMutex();
    scheduler.preparation.set(taskId, lock);
  }
  const prepared = await lock.runExclusive(async () => {
    args.logger.update({
      currentTask: ref.group.taskKey,
      phase: "preparing task",
      lastEvent: `preparing ${ref.group.taskKey}`,
    });
    return await prepareTask({
      row: ref.group.row,
      index: ref.index,
      outDir: args.options.outDir,
      uploadExcludes: scheduler.uploadExcludes,
      logger: args.logger,
      appendStatus: async (record) => await appendJsonl(statusPath, record),
    });
  });
  const managerOptions = { operationTimeoutMs: DEFAULT_SANDBOX_OPERATION_TIMEOUT_MS };
  const manager = args.options.config.sandbox === "e2b"
    ? new E2BSandboxManager(prepared.modal, managerOptions)
    : new ModalSandboxManager(prepared.modal, managerOptions);
  let result: GrpoGroupResult;
  try {
    result = await runGroupWithContinuation(
      groupOptions({
        ...args,
        group: ref.group,
        id: ref.groupId,
        outDir: ref.outDir,
        prepared,
        manager,
        uploadExcludes: scheduler.uploadExcludes,
      }),
      {
        outDir: ref.outDir,
        trajectoryCount: args.options.config.trajectories,
        maxTurns: args.options.config.maxTurns,
      },
    );
    // E2B snapshots never expire. Once the group result is durable nothing
    // resumes from its turn snapshots, including ones an earlier attempt of
    // this group made, so every snapshot its trajectories recorded goes; the
    // root stays for later epochs of the task.
    if (manager instanceof E2BSandboxManager) {
      await discardGroupSnapshots(manager, ref.outDir).catch((error: unknown) =>
        args.logger.warn("E2B snapshot cleanup failed; the group result stands", {
          groupId: ref.groupId,
          cause: error instanceof Error ? error.message : String(error),
        })
      );
    }
  } finally {
    await manager.close();
  }
  args.groups.push(result);
  await appendJsonl(statusPath, {
    event: "group_completed",
    groupId: ref.groupId,
    taskKey: ref.group.taskKey,
    costUsd: result.totalCostUsd,
    passed: result.passedTrajectoryCount,
    policyVersions: result.policyVersions,
    createdAt: nowIso(),
  });
  await writeSummary(scheduler);
  args.logger.update({
    completed: args.groups.length,
    lastEvent: `${ref.group.taskKey}: $${result.totalCostUsd.toFixed(2)}`,
  });
}

async function planAndApplyUpdate(scheduler: Scheduler, batch: GroupRef[]): Promise<void> {
  const number = scheduler.nextUpdateNumber;
  scheduler.nextUpdateNumber += 1;
  const { kept, staleCount } = await updateDecisions(scheduler, batch);
  const plan: UpdatePlan = {
    schemaVersion: 1,
    kind: "grpo_update_plan",
    updateId: updateId(scheduler.args.options.runId, number),
    groupIds: batch.map((ref) => ref.groupId),
    policyVersion: scheduler.version,
    decisionCount: kept.length,
    staleDecisionCount: staleCount,
    createdAt: nowIso(),
  };
  await writeJson(join(updateDir(scheduler.args.options.outDir, number), "plan.json"), plan);
  await applyUpdate(scheduler, plan, number);
}

// Applies a planned update exactly once (recovering one the server already
// applied) and advances the version rollouts sample from next.
async function applyUpdate(scheduler: Scheduler, plan: UpdatePlan, number: number): Promise<void> {
  const { args } = scheduler;
  const dir = updateDir(args.options.outDir, number);
  const refs = groupRefs(args.options, args.state).filter((ref) =>
    plan.groupIds.includes(ref.groupId)
  );
  const { kept } = await updateDecisions(scheduler, refs, plan.policyVersion);
  const policyUpdate = kept.length === 0
    ? null
    : await recoverGrpoPolicyUpdate({
        outDir: dir,
        updateId: plan.updateId,
        policyVersion: plan.policyVersion,
        decisions: kept.map(
          ({ policyVersion: _policyVersion, trajectoryId: _trajectoryId, ...decision }) => decision,
        ),
        policyClient: args.policyClient,
      });
  const result: UpdateRecord = {
    ...plan,
    nextPolicyVersion: policyUpdate?.policyVersion ?? plan.policyVersion,
    policyUpdate,
  };
  await writeJson(join(dir, "result.json"), result);
  args.updates.push(result);
  scheduler.version = result.nextPolicyVersion;
  await appendJsonl(scheduler.statusPath, {
    event: "update_completed",
    updateId: plan.updateId,
    groupIds: plan.groupIds,
    decisionCount: plan.decisionCount,
    staleDecisionCount: plan.staleDecisionCount,
    policyVersion: result.nextPolicyVersion,
    createdAt: nowIso(),
  });
  await writeSummary(scheduler);
  args.logger.update({ phase: "policy updated", lastEvent: `policy v${result.nextPolicyVersion}` });
}

async function updateDecisions(
  scheduler: Scheduler,
  batch: GroupRef[],
  policyVersion = scheduler.version,
) {
  const maxLag = scheduler.args.options.config.maxPolicyLag;
  let staleCount = 0;
  const kept = (await Promise.all(batch.map(async (ref) => {
    const decisions = await readUpdateDecisions(ref.outDir);
    const fresh = decisions.filter((decision) => policyVersion - decision.policyVersion <= maxLag);
    staleCount += decisions.length - fresh.length;
    // Every trajectory keeps an equal share of the update: its surviving
    // decisions split the weight its dropped ones gave up.
    const perTrajectory = new Map<string, number>();
    for (const decision of fresh) {
      perTrajectory.set(decision.trajectoryId, (perTrajectory.get(decision.trajectoryId) ?? 0) + 1);
    }
    return fresh.map((decision) => ({
      ...decision,
      weight: 1 / perTrajectory.get(decision.trajectoryId)!,
    }));
  }))).flat();
  return { kept, staleCount };
}

async function writeSummary(scheduler: Scheduler): Promise<void> {
  const { options, state, groups, updates } = scheduler.args;
  await writeRunSummary(
    options.outDir,
    createRunSummary(options, state, groups, updates, scheduler.version, "running"),
  );
}

function groupOptions(args: {
  options: RunOptions;
  experiment: ProductionRoutingExperiment;
  policyClient: GrpoPolicyClient;
  logger: ProgressLogger;
  group: TaskGroup;
  id: string;
  outDir: string;
  prepared: PreparedTask;
  manager: TrajectoryRunManager;
  uploadExcludes: string[];
}): RunGrpoTaskGroupOptions {
  const { config } = args.options;
  return {
    groupId: args.id,
    groupSeed: args.group.seed,
    outDir: args.outDir,
    manager: args.manager,
    experiment: args.experiment,
    evals: args.group.evals,
    lease: config.lease,
    policyClient: args.policyClient,
    trajectoryCount: config.trajectories,
    trajectoryConcurrency: config.trajectoryConcurrency,
    updatePolicy: args.options.mode === "train",
    run: {
      task: args.prepared.bundle.task,
      message: args.prepared.bundle.prompt,
      workingDir: args.prepared.bundle.repoDir,
      outDir: args.outDir,
      sandbox: args.prepared.modal,
      setupCommands: args.prepared.setupCommands,
      uploadExcludes: args.uploadExcludes,
      testCommand: args.prepared.bundle.testCommand,
      testFiles: args.prepared.bundle.testFiles,
      maxTurns: config.maxTurns,
      modelTimeoutMs: DEFAULT_SWEBENCH_MODEL_TIMEOUT_MS,
      toolTimeoutMs: DEFAULT_SWEBENCH_TOOL_TIMEOUT_MS,
      testTimeoutMs: args.prepared.testTimeoutMs ?? DEFAULT_SWEBENCH_TEST_TIMEOUT_MS,
      sandboxOperationTimeoutMs: DEFAULT_SANDBOX_OPERATION_TIMEOUT_MS,
      setupHeartbeatIntervalMs: DEFAULT_BASE_SNAPSHOT_HEARTBEAT_INTERVAL_MS,
      setupStaleWarningMs: DEFAULT_BASE_SNAPSHOT_STALE_WARNING_MS,
      runId: args.id,
      rootSnapshotCache: args.prepared.rootSnapshotCache,
      resumeFromExisting: true,
      gradeTest: args.prepared.gradeTest,
      onProgress: async (event) => {
        args.logger.update({
          phase: event.phase,
          lastEvent: event.message,
          currentTask: args.group.taskKey,
        });
      },
    },
  };
}

// A model or turn error leaves a trajectory without a verifier outcome but
// with a resumable snapshot; keep continuing while each retry makes progress.
async function runGroupWithContinuation(
  options: RunGrpoTaskGroupOptions,
  limits: { outDir: string; trajectoryCount: number; maxTurns: number },
): Promise<GrpoGroupResult> {
  let completedTurns = await groupCompletedTurns(limits.outDir, limits.trajectoryCount);
  for (let attempt = 0; ; attempt += 1) {
    try {
      return await runGrpoTaskGroup(options);
    } catch (error) {
      if (!isIncompleteTrajectoryError(error) || attempt >= limits.maxTurns * limits.trajectoryCount) {
        throw error;
      }
      const nextCompletedTurns = await groupCompletedTurns(limits.outDir, limits.trajectoryCount);
      if (nextCompletedTurns <= completedTurns) throw error;
      completedTurns = nextCompletedTurns;
    }
  }
}

// Stops before a batch whose groups could each cost as much as the priciest
// group so far and together overrun the budget.
async function discardGroupSnapshots(manager: E2BSandboxManager, outDir: string): Promise<void> {
  const { rootSnapshotId } = await readJson<{ rootSnapshotId: string }>(
    join(outDir, RESULT_MANIFEST_FILE),
  );
  const resultsDir = join(outDir, "trajectory-results");
  const snapshots = new Set<string>();
  const files = (await readdir(resultsDir)).filter((file) => /^rollout-\d+\.json$/.test(file));
  for (const file of files) {
    const result = await readJson<RunTrajectoryResult>(join(resultsDir, file));
    snapshots.add(result.record.finalSnapshotId);
    for (const ref of result.preTurnSnapshots) snapshots.add(ref.snapshotId);
    for (const step of result.steps) snapshots.add(step.turn.snapshotId);
  }
  await manager.discardSnapshots(snapshots, new Set([rootSnapshotId]));
}

// Prices each group that would be in flight at the priciest group so far.
function budgetWouldBeExceeded(
  groups: GrpoGroupResult[],
  inFlight: number,
  budgetUsd: number,
): boolean {
  if (groups.length === 0) return false;
  return totalCost(groups) + inFlight * Math.max(...groups.map((group) => group.totalCostUsd)) >
    budgetUsd;
}

function totalCost(groups: GrpoGroupResult[]): number {
  return groups.reduce((total, group) => total + group.totalCostUsd, 0);
}

export function createRunSummary(
  options: RunOptions,
  state: Pick<RunState, "groups"> | undefined,
  groups: GrpoGroupResult[],
  updates: UpdateRecord[],
  policyVersion: number,
  status: RunSummary["status"],
  error?: string,
): RunSummary {
  const trajectoryCount = groups.reduce((total, group) => total + group.trajectoryCount, 0);
  return {
    schemaVersion: 1,
    kind: "grpo_run_summary",
    mode: options.mode,
    runId: options.runId,
    status,
    completedGroupCount: groups.length,
    groupCount: state?.groups.length ?? 0,
    passRate: trajectoryCount === 0
      ? null
      : groups.reduce((total, group) => total + group.passedTrajectoryCount, 0) / trajectoryCount,
    totalProviderCostUsd: totalCost(groups),
    budgetUsd: options.config.budgetUsd,
    policyVersion,
    updates,
    groups,
    ...(error === undefined ? {} : { error }),
    updatedAt: nowIso(),
  };
}

export async function writeRunSummary(outDir: string, summary: RunSummary): Promise<void> {
  await writeTextAtomically(join(outDir, "summary.json"), `${JSON.stringify(summary, null, 2)}\n`);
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
    const turns = (await readJson<{ record?: { turns?: unknown } }>(path)).record?.turns;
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
