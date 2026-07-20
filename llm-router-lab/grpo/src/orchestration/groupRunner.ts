import { join } from "node:path";

import { DEFAULT_AGENT_INSTRUCTIONS } from "../agent/defaults.js";
import { createRootNodeState } from "../agent/nodeState.js";
import { normalizeRunOptions } from "../agent/runOptions.js";
import { resolveRootSnapshot } from "../agent/rootSnapshot.js";
import {
  initializeTrajectoryArtifacts,
  writeTrajectoryArtifacts,
  type TrajectoryArtifacts,
} from "../agent/trajectoryArtifacts.js";
import { runTrajectory } from "../agent/trajectoryRunner.js";
import type { RunTrajectoryResult } from "../agent/trajectoryTypes.js";
import type { SandboxRunOptions } from "../agent/types.js";
import { DEFAULT_UPLOAD_EXCLUDES } from "../sandbox/defaults.js";
import { resolveUploadExcludes } from "../sandbox/uploadExcludes.js";
import { pathExists, writeJson } from "../storage/json.js";
import type { JsonObject } from "../types.js";
import { mapWithConcurrency } from "../utils/concurrency.js";
import { nowIso } from "../utils/time.js";
import {
  combineTrajectoryContinuation,
  createGroupManifestSpec,
  readCompletedGroup,
  readGroupManifest,
  readRecordedDecisions,
  readStoredTrajectoryResult,
  resumableTrajectoryResult,
} from "./groupArtifacts.js";
import {
  assertResumePolicyVersion,
  updateGroupPolicy,
} from "./groupPolicyUpdate.js";
import type { GrpoGroupResult, RunGrpoTaskGroupOptions } from "./groupTypes.js";
import { trajectoryCostUsd, type GrpoTrajectoryOutcome } from "./reward.js";
import { routingRequestForNodeState } from "./routingRequest.js";
import { GrpoTrajectoryTurnSelector, type GrpoTurnDecision } from "./turnSelector.js";

interface GroupContext {
  run: SandboxRunOptions;
  artifacts: TrajectoryArtifacts;
  rootSnapshotId: string;
}

interface TrajectoryProgress {
  completed: Array<RunTrajectoryResult | undefined>;
  resumable: Array<RunTrajectoryResult | undefined>;
  existing: Array<RunTrajectoryResult | undefined>;
}

export async function runGrpoTaskGroup(
  options: RunGrpoTaskGroupOptions,
): Promise<GrpoGroupResult> {
  validateOptions(options);
  const completedGroup = await readCompletedGroup(options.outDir, options.groupId);
  if (completedGroup !== undefined) return completedGroup;

  const context = await prepareGroup(options);
  const progress = await loadTrajectoryProgress(options, context.run.maxTurns);
  const selectors = await createTurnSelectors(options, context.artifacts, progress.existing);
  await assertResumePolicyVersion(options.policyClient, selectors, progress.existing);

  const trajectories = await runTrajectories(options, context, progress, selectors);
  await writeTrajectoryArtifacts(context.artifacts, trajectories);
  const outcomes = trajectoryOutcomes(
    trajectories,
    selectors,
    options.preferenceBonusWeight ?? 0,
    new Set(options.preferredModels ?? []),
  );
  const policy = await updateGroupPolicy({
    outDir: options.outDir,
    groupId: options.groupId,
    selectors,
    outcomes,
    policyClient: options.policyClient,
    updatePolicy: options.updatePolicy ?? true,
    ...(options.preferenceBonusWeight === undefined
      ? {}
      : { preferenceBonusWeight: options.preferenceBonusWeight }),
  });

  const result: GrpoGroupResult = {
    schemaVersion: 1,
    kind: "grpo_group_result",
    groupId: options.groupId,
    taskId: context.run.task.taskId,
    groupSeed: options.evalPermutation.seed,
    trajectoryCount: options.trajectoryCount,
    policyVersion: policy.policyVersion,
    nextPolicyVersion: policy.policyUpdate?.policyVersion ?? policy.policyVersion,
    totalCostUsd: outcomes.reduce((total, outcome) => total + outcome.costUsd, 0),
    rewardGroup: policy.rewardGroup,
    policyUpdate: policy.policyUpdate,
    createdAt: nowIso(),
  };
  await writeJson(join(options.outDir, "group-result.json"), result);
  return result;
}

async function prepareGroup(options: RunGrpoTaskGroupOptions): Promise<GroupContext> {
  const run = normalizeRunOptions(options.run);
  const resuming = await pathExists(options.outDir);
  const artifacts = await initializeTrajectoryArtifacts({
    outDir: options.outDir,
    preserveExisting: resuming,
  });
  const rootState = createRootNodeState({
    task: run.task,
    message: run.message,
    instructions: DEFAULT_AGENT_INSTRUCTIONS,
  });
  const initialRoutingState = await options.experiment.buildRoutingState({
    request: routingRequestForNodeState(rootState),
    evals: options.evalPermutation.evals,
  });
  const initialCandidates = routingCandidates(initialRoutingState.routing);
  const manifestSpec = createGroupManifestSpec(options, run.task, initialCandidates);
  const existingManifest = resuming
    ? await readGroupManifest(artifacts.runPath, manifestSpec)
    : undefined;

  let rootSnapshotId = existingManifest?.rootSnapshotId;
  if (rootSnapshotId === undefined || !(await options.manager.snapshotExists(rootSnapshotId))) {
    ({ rootSnapshotId } = await resolveRootSnapshot({
      run,
      manager: options.manager,
      rootState,
      uploadExcludes: resolveUploadExcludes(run.uploadExcludes ?? DEFAULT_UPLOAD_EXCLUDES),
      artifacts,
      runId: options.groupId,
    }));
  }
  await writeJson(artifacts.runPath, {
    ...manifestSpec,
    rootSnapshotId,
    createdAt: existingManifest?.createdAt ?? nowIso(),
  });
  return { run, artifacts, rootSnapshotId };
}

async function loadTrajectoryProgress(
  options: RunGrpoTaskGroupOptions,
  maxTurns: number,
): Promise<TrajectoryProgress> {
  const stored = await Promise.all(
    Array.from({ length: options.trajectoryCount }, async (_, index) =>
      await readStoredTrajectoryResult(options.outDir, trajectoryId(index)),
    ),
  );
  const completed = stored.map((result) =>
    result?.record.testsPassed === true || result?.record.testsPassed === false
      ? result
      : undefined,
  );
  const resumable = await Promise.all(
    stored.map(async (result, index) =>
      completed[index] === undefined
        ? await resumableTrajectoryResult(result, maxTurns, options.manager)
        : undefined,
    ),
  );
  const existing = completed.map((result, index) => result ?? resumable[index]);
  return { completed, resumable, existing };
}

async function createTurnSelectors(
  options: RunGrpoTaskGroupOptions,
  artifacts: TrajectoryArtifacts,
  existingResults: Array<RunTrajectoryResult | undefined>,
): Promise<GrpoTrajectoryTurnSelector[]> {
  return await Promise.all(
    Array.from({ length: options.trajectoryCount }, async (_, index) => {
      const id = trajectoryId(index);
      const existing = existingResults[index];
      const existingDecisions = existing === undefined
        ? undefined
        : (await readRecordedDecisions(artifacts.artifactsRoot, id)).slice(
            0,
            existing.record.turns,
          );
      return new GrpoTrajectoryTurnSelector({
        experiment: options.experiment,
        evals: options.evalPermutation.evals,
        policyClient: options.policyClient,
        groupSeed: options.evalPermutation.seed,
        trajectoryId: id,
        artifactsRoot: artifacts.artifactsRoot,
        routerHistoryCharBudget: options.routerHistoryCharBudget,
        existingDecisions,
      });
    }),
  );
}

async function runTrajectories(
  options: RunGrpoTaskGroupOptions,
  context: GroupContext,
  progress: TrajectoryProgress,
  selectors: GrpoTrajectoryTurnSelector[],
): Promise<RunTrajectoryResult[]> {
  const results = await mapWithConcurrency(
    selectors,
    options.trajectoryConcurrency,
    async (selector, index) => {
      const completed = progress.completed[index];
      if (completed !== undefined) return completed;
      const resumable = progress.resumable[index];
      const continuation = await runTrajectory({
        manager: options.manager,
        runId: options.groupId,
        run: context.run,
        trajectoryId: trajectoryId(index),
        policy: "grpo",
        start: resumable === undefined
          ? { snapshotId: context.rootSnapshotId, depth: 0 }
          : {
              snapshotId: resumable.record.finalSnapshotId,
              depth: resumable.record.turns,
            },
        modelForTurn: async (turnIndex, state) =>
          await selector.runtimeSelectionForTurn(turnIndex, state),
        artifactsRoot: context.artifacts.artifactsRoot,
      });
      const result = resumable === undefined
        ? continuation
        : combineTrajectoryContinuation(resumable, continuation);
      await writeJson(
        join(options.outDir, "trajectory-results", `${trajectoryId(index)}.json`),
        result,
      );
      return result;
    },
  );
  return results.map((result) => {
    if (result === undefined) {
      throw new Error("GRPO group did not produce every trajectory result");
    }
    return result;
  });
}

function trajectoryOutcomes(
  trajectories: RunTrajectoryResult[],
  selectors: GrpoTrajectoryTurnSelector[],
  preferenceBonusWeight: number,
  preferredModels: ReadonlySet<string>,
): GrpoTrajectoryOutcome[] {
  return trajectories.map((result, index) => {
    if (result.record.testsPassed === undefined) {
      throw new Error(
        `GRPO trajectory ${result.record.trajectoryId} has no trusted verifier outcome ` +
          `(${result.record.status})`,
      );
    }
    const selector = selectors[index];
    if (selector === undefined) {
      throw new Error(`Missing GRPO selector for trajectory ${result.record.trajectoryId}`);
    }
    const decisions = selector.decisions;
    return {
      trajectoryId: result.record.trajectoryId,
      testsPassed: result.record.testsPassed,
      costUsd: trajectoryCostUsd(result.steps.map((step) => step.turn)),
      ...(preferenceBonusWeight === 0
        ? {}
        : {
            preferredActionShare: preferredActionShare(decisions, preferredModels),
          }),
    };
  });
}

export function preferredActionShare(
  decisions: readonly GrpoTurnDecision[],
  preferredModels: ReadonlySet<string>,
): number {
  if (decisions.length === 0) return 0;
  return decisions.filter((decision) =>
    preferredModels.has((decision.servedCandidate ?? decision.candidate).model)
  ).length /
    decisions.length;
}

function routingCandidates(
  routing: JsonObject,
): Array<{ model: string; reasoningEffort: string }> {
  const candidates = routing["candidates"];
  if (!Array.isArray(candidates) || candidates.length < 2) {
    throw new Error("GRPO initial routing state requires at least two candidates");
  }
  return candidates.map((candidate) => {
    if (typeof candidate !== "object" || candidate === null || Array.isArray(candidate)) {
      throw new Error("GRPO initial routing candidate is invalid");
    }
    const model = candidate["model"];
    const reasoningEffort = candidate["reasoningEffort"];
    if (typeof model !== "string" || typeof reasoningEffort !== "string") {
      throw new Error("GRPO initial routing candidate identity is invalid");
    }
    return { model, reasoningEffort };
  });
}

function trajectoryId(index: number): string {
  return `rollout-${String(index + 1).padStart(3, "0")}`;
}

function validateOptions(options: RunGrpoTaskGroupOptions): void {
  if (options.groupId.length === 0) throw new Error("GRPO group id must not be empty");
  const minimumTrajectoryCount = (options.updatePolicy ?? true) ? 2 : 1;
  if (!Number.isInteger(options.trajectoryCount) || options.trajectoryCount < minimumTrajectoryCount) {
    throw new Error(
      `GRPO trajectory count must be an integer of at least ${minimumTrajectoryCount}`,
    );
  }
  const preferenceBonusWeight = options.preferenceBonusWeight ?? 0;
  if (
    !Number.isFinite(preferenceBonusWeight) ||
    preferenceBonusWeight < 0 ||
    preferenceBonusWeight >= 0.95
  ) {
    throw new Error("GRPO preference bonus weight must be finite and in [0, 0.95)");
  }
  if (preferenceBonusWeight > 0 && (options.preferredModels?.length ?? 0) === 0) {
    throw new Error("GRPO preference bonus requires at least one preferred model");
  }
  if (
    options.routerHistoryCharBudget !== undefined &&
    (!Number.isSafeInteger(options.routerHistoryCharBudget) ||
      options.routerHistoryCharBudget < 512)
  ) {
    throw new Error("GRPO router history character budget must be an integer of at least 512");
  }
  if (
    !Number.isInteger(options.trajectoryConcurrency) ||
    options.trajectoryConcurrency < 1 ||
    options.trajectoryConcurrency > options.trajectoryCount
  ) {
    throw new Error("GRPO trajectory concurrency must be between one and trajectory count");
  }
}
