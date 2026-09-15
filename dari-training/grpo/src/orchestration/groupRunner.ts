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
import type {
  ProductionRoutingCandidate, ProductionRoutingState } from "../routing/productionRouting.js";
import { pathExists, writeJson } from "../storage/json.js";
import type { JsonObject } from "../types.js";
import { mapWithConcurrency } from "../utils/concurrency.js";
import { nowIso } from "../utils/time.js";
import {
  auditCandidateEvalCoverage,
  constrainProductionRoutingExperiment,
  requireEligibleCandidates,
} from "./candidateCoverage.js";
import { createEvalCatalogSnapshot } from "./evalPermutation.js";
import {
  combineTrajectoryContinuation,
  createGroupManifestSpec,
  readCompletedGroup,
  readGroupManifest,
  assertContiguousDecisions,
  readLeaseObservation,
  readPrefixHits,
  readRecordedDecisions,
  recordedDecisionTurnCoverage,
  readStoredTrajectoryResult,
  resumableTrajectoryResult,
} from "./groupArtifacts.js";
import {
  assertResumePolicyVersion,
  updateGroupPolicy,
} from "./groupPolicyUpdate.js";
import type { GrpoGroupResult, RunGrpoTaskGroupOptions } from "./groupTypes.js";
import { trajectoryCostUsd, type GrpoTrajectoryOutcome } from "./reward.js";
import { interactionRequestForNodeState } from "../routing/interactionRequest.js";
import { GrpoTrajectoryTurnSelector, type GrpoTurnDecision } from "./turnSelector.js";

interface GroupContext {
  run: SandboxRunOptions;
  artifacts: TrajectoryArtifacts;
  rootSnapshotId: string;
  experiment: RunGrpoTaskGroupOptions["experiment"];
  // The group's full eligible roster; anonymous action letters are assigned
  // over it so each candidate keeps one letter for a whole trajectory.
  eligibleCandidates: ProductionRoutingCandidate[];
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
  const progress = await loadTrajectoryProgress(
    options,
    context.run.maxTurns,
    context.artifacts.artifactsRoot,
  );
  const selectors = await createTurnSelectors(
    options,
    context.experiment,
    context.eligibleCandidates,
    context.artifacts,
    progress.existing,
  );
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
    ...(options.agentStepPenaltyWeight === undefined
      ? {}
      : { agentStepPenaltyWeight: options.agentStepPenaltyWeight }),
    ...(options.thinkingTokenPenaltyWeight === undefined
      ? {}
      : { thinkingTokenPenaltyWeight: options.thinkingTokenPenaltyWeight }),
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
  const existingOutDir = await pathExists(options.outDir);
  const artifacts = await initializeTrajectoryArtifacts({
    outDir: options.outDir,
    preserveExisting: existingOutDir,
  });
  const rootState = createRootNodeState({
    task: run.task,
    message: run.message,
    instructions: DEFAULT_AGENT_INSTRUCTIONS,
  });
  const interaction = interactionRequestForNodeState(rootState);
  const availableRoutingState = await options.experiment.buildRoutingState({
    interaction,
    evals: options.evalPermutation.evals,
  });
  const availableCandidates = routingCandidates(availableRoutingState.routing);
  const candidateEvalCoverage = auditCandidateEvalCoverage({
    cards: createEvalCatalogSnapshot({
      routerId: "grpo_candidate_coverage",
      capturedAt: nowIso(),
      catalog: options.experiment.publicEvalCatalog,
    }).cards,
    candidates: availableCandidates,
    imputeEvalScores: options.imputeEvalScores ?? false,
  });
  const eligibleCandidates = requireEligibleCandidates(candidateEvalCoverage);
  const experiment = constrainProductionRoutingExperiment(
    options.experiment,
    eligibleCandidates,
  );
  const initialRoutingState = await experiment.buildRoutingState({
    interaction,
    evals: options.evalPermutation.evals,
  });
  const initialCandidates = routingCandidates(initialRoutingState.routing);
  const manifestSpec = createGroupManifestSpec(
    options,
    run.task,
    initialCandidates,
    candidateEvalCoverage,
  );
  const existingManifest = await pathExists(artifacts.runPath)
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
  return { run, artifacts, rootSnapshotId, experiment, eligibleCandidates };
}

async function loadTrajectoryProgress(
  options: RunGrpoTaskGroupOptions,
  maxTurns: number,
  artifactsRoot: string,
): Promise<TrajectoryProgress> {
  const stored = await Promise.all(
    Array.from({ length: options.trajectoryCount }, async (_, index) =>
      await readStoredTrajectoryResult(options.outDir, trajectoryId(index)),
    ),
  );
  const completed = await Promise.all(
    stored.map(async (result, index) =>
      (result?.record.testsPassed === true || result?.record.testsPassed === false) &&
        await hasRecordedDecisionPrefix(
          artifactsRoot,
          trajectoryId(index),
          result.record.turns,
        )
        ? result
        : undefined
    ),
  );
  const resumable = await Promise.all(
    stored.map(async (result, index) => {
      if (completed[index] !== undefined) return undefined;
      const resumable = await resumableTrajectoryResult(result, maxTurns, options.manager);
      if (resumable === undefined) return undefined;
      return await hasRecordedDecisionPrefix(
        artifactsRoot,
        trajectoryId(index),
        resumable.record.turns,
      )
        ? resumable
        : undefined;
    }),
  );
  const existing = completed.map((result, index) => result ?? resumable[index]);
  return { completed, resumable, existing };
}

async function hasRecordedDecisionPrefix(
  artifactsRoot: string,
  trajectoryId: string,
  turnCount: number,
): Promise<boolean> {
  if (turnCount <= 0) return false;
  try {
    const decisions = (await readRecordedDecisions(artifactsRoot, trajectoryId)).filter(
      (decision) => decision.turnIndex < turnCount,
    );
    assertContiguousDecisions(decisions, trajectoryId);
    return recordedDecisionTurnCoverage(decisions) >= turnCount;
  } catch (error) {
    if (
      error instanceof Error &&
      error.message ===
        `Completed GRPO trajectory ${trajectoryId} has no recorded policy decisions`
    ) {
      return false;
    }
    throw error;
  }
}

async function createTurnSelectors(
  options: RunGrpoTaskGroupOptions,
  experiment: RunGrpoTaskGroupOptions["experiment"],
  eligibleCandidates: ProductionRoutingCandidate[],
  artifacts: TrajectoryArtifacts,
  existingResults: Array<RunTrajectoryResult | undefined>,
): Promise<GrpoTrajectoryTurnSelector[]> {
  return await Promise.all(
    Array.from({ length: options.trajectoryCount }, async (_, index) => {
      const id = trajectoryId(index);
      const existing = existingResults[index];
      const existingDecisions = existing === undefined
        ? undefined
        : (await readRecordedDecisions(artifacts.artifactsRoot, id)).filter(
            (decision) => decision.turnIndex < existing.record.turns,
          );
      if (existingDecisions !== undefined) {
        assertContiguousDecisions(existingDecisions, id);
      }
      const lastDecision = existingDecisions?.at(-1);
      const lastDecisionTurn = lastDecision?.turnIndex ?? -1;
      // The next decision fires when the last recorded commitment runs out.
      const nextDecisionTurn =
        lastDecision === undefined
          ? 0
          : lastDecision.turnIndex + (lastDecision.leaseTurns ?? 1);
      const restoredLeaseObservation = existingDecisions === undefined
        ? undefined
        : await readLeaseObservation(
            artifacts.artifactsRoot,
            id,
            lastDecisionTurn,
            nextDecisionTurn,
          );
      const restoredPrefixState = existingDecisions === undefined
        ? undefined
        : await readPrefixHits(artifacts.artifactsRoot, id);
      return new GrpoTrajectoryTurnSelector({
        experiment,
        allCandidates: eligibleCandidates,
        evals: options.evalPermutation.evals,
        policyClient: options.policyClient,
        groupId: options.groupId,
        groupSeed: options.evalPermutation.seed,
        trajectoryId: id,
        artifactsRoot: artifacts.artifactsRoot,
        routerHistoryCharBudget: options.routerHistoryCharBudget,
        leaseTurns: options.leaseTurns,
        decisionTurnLag: options.decisionTurnLag,
        evalScoreFormat: options.evalScoreFormat,
        existingDecisions,
        ...(restoredLeaseObservation === undefined
          ? {}
          : {
              restoredLeaseObservation:
                restoredLeaseObservation as unknown as ProductionRoutingState,
            }),
        ...(restoredPrefixState === undefined
          ? {}
          : { restoredPrefixHits: restoredPrefixState.hits }),
        ...(restoredPrefixState?.lastServedCandidate == null
          ? {}
          : {
              restoredServedCandidate:
                restoredPrefixState.lastServedCandidate as unknown as {
                  model: string;
                  reasoningEffort: string;
                },
            }),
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
      turnCount: result.record.turns,
      modelCallCount: result.record.modelCalls,
      ...(preferenceBonusWeight === 0
        ? {}
        : {
            preferredActionShare: preferredActionShare(decisions, preferredModels),
          }),
      // Always recorded, penalty or not: how much the policy actually thought
      // is the first thing to look at when a run's router latency moves.
      // Averaged per decision rather than summed, so this measures how verbose
      // each decision was and not how many turns the trajectory ran. Summing
      // would make a concise long trajectory look worse than a rambling short
      // one, and would double-count what the agent step penalty already grades.
      thinkingTokenCount: Math.round(
        decisions.reduce(
          (total, decision) => total + (decision.sample.thinkingTokenCount ?? 0),
          0,
        ) /
          Math.max(decisions.length, 1),
      ),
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
  const agentStepPenaltyWeight = options.agentStepPenaltyWeight ?? 0;
  if (
    !Number.isFinite(agentStepPenaltyWeight) ||
    agentStepPenaltyWeight < 0 ||
    agentStepPenaltyWeight >= 0.95
  ) {
    throw new Error("GRPO agent step penalty weight must be finite and in [0, 0.95)");
  }
  const preferenceBonusWeight = options.preferenceBonusWeight ?? 0;
  if (
    !Number.isFinite(preferenceBonusWeight) ||
    preferenceBonusWeight < 0 ||
    preferenceBonusWeight >= 0.95
  ) {
    throw new Error("GRPO preference bonus weight must be finite and in [0, 0.95)");
  }
  if (agentStepPenaltyWeight + preferenceBonusWeight >= 0.95) {
    throw new Error("GRPO agent step penalty and preference bonus weights must sum to less than 0.95");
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
  const leaseTurns = options.leaseTurns ?? [];
  if (leaseTurns.some((turns) => !Number.isSafeInteger(turns) || turns <= 0)) {
    throw new Error("GRPO lease turns must be positive safe integers");
  }
  if (new Set(leaseTurns).size !== leaseTurns.length) {
    throw new Error("GRPO lease turns must be unique");
  }
  const lag = options.decisionTurnLag ?? 0;
  if (!Number.isSafeInteger(lag) || lag < 0) {
    throw new Error("GRPO decision turn lag must be a non-negative safe integer");
  }
  if (leaseTurns.length > 0 && lag >= Math.min(...leaseTurns)) {
    throw new Error("GRPO decision turn lag must be shorter than the shortest lease");
  }
  if (
    !Number.isInteger(options.trajectoryConcurrency) ||
    options.trajectoryConcurrency < 1 ||
    options.trajectoryConcurrency > options.trajectoryCount
  ) {
    throw new Error("GRPO trajectory concurrency must be between one and trajectory count");
  }
}
