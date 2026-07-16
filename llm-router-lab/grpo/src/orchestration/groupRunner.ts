import { access, readFile } from "node:fs/promises";
import { join } from "node:path";

import { DEFAULT_AGENT_INSTRUCTIONS } from "../agent/defaults.js";
import { createRootNodeState } from "../agent/nodeState.js";
import { normalizeRunOptions } from "../agent/runOptions.js";
import { resolveRootSnapshot } from "../agent/rootSnapshot.js";
import {
  initializeTreeSearchArtifacts,
  writeTrajectoryArtifacts,
} from "../agent/treeArtifacts.js";
import { runTrajectory } from "../agent/trajectoryRunner.js";
import type { RunTrajectoryResult } from "../agent/trajectoryTypes.js";
import type { SandboxRunOptions } from "../agent/types.js";
import { parseModelSpec } from "../models/modelRegistry.js";
import type { TreeSearchSandboxManager } from "../sandbox/runtime.js";
import { DEFAULT_UPLOAD_EXCLUDES } from "../sandbox/defaults.js";
import { resolveUploadExcludes } from "../sandbox/uploadExcludes.js";
import type { ProductionRoutingExperiment } from "../routing/productionRouting.js";
import { writeJson, writeTextAtomically } from "../storage/jsonl.js";
import type { JsonObject, ModelRef } from "../types.js";
import { mapWithConcurrency } from "../utils/concurrency.js";
import { nowIso } from "../utils/time.js";
import type { GrpoEvalPermutation } from "./evalPermutation.js";
import {
  GrpoPolicyClient,
  parseGrpoPolicyUpdateResult,
  type GrpoPolicyUpdateDecision,
  type GrpoPolicyUpdateResult,
} from "./policyClient.js";
import { buildGrpoRewardGroup, trajectoryCostUsd, type GrpoRewardGroup } from "./reward.js";
import { routingRequestForNodeState } from "./routingRequest.js";
import {
  GrpoTrajectoryTurnSelector,
  type GrpoTurnDecision,
} from "./turnSelector.js";

export interface GrpoGroupResult extends JsonObject {
  schemaVersion: 1;
  kind: "grpo_group_result";
  groupId: string;
  taskId: string;
  groupSeed: number;
  trajectoryCount: number;
  policyVersion: number;
  nextPolicyVersion: number;
  totalCostUsd: number;
  rewardGroup: GrpoRewardGroup | null;
  policyUpdate: GrpoPolicyUpdateResult | null;
  createdAt: string;
}

export async function runGrpoTaskGroup(options: {
  groupId: string;
  outDir: string;
  run: SandboxRunOptions;
  manager: TreeSearchSandboxManager;
  experiment: ProductionRoutingExperiment;
  evalPermutation: GrpoEvalPermutation;
  policyClient: GrpoPolicyClient;
  trajectoryCount: number;
  trajectoryConcurrency: number;
  updatePolicy?: boolean;
  preferenceBonusWeight?: number;
  preferredModels?: string[];
  routerHistoryCharBudget?: number;
}): Promise<GrpoGroupResult> {
  validateOptions(options);
  const completedGroup = await readCompletedGroup(options.outDir, options.groupId);
  if (completedGroup !== undefined) {
    return completedGroup;
  }
  const run = normalizeRunOptions(options.run);
  const resuming = await pathExists(options.outDir);
  const artifacts = await initializeTreeSearchArtifacts({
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
  const recordModel = parseModelSpec(
    `${initialCandidates.at(-1)?.model}:${initialCandidates.at(-1)?.reasoningEffort}`,
  );
  const uploadExcludes = resolveUploadExcludes(run.uploadExcludes ?? DEFAULT_UPLOAD_EXCLUDES);
  const existingManifest = resuming
    ? await readManifest(artifacts.runPath, options, run.task.taskId, initialCandidates)
    : undefined;
  let rootSnapshotId = existingManifest?.rootSnapshotId;
  if (rootSnapshotId === undefined || !(await options.manager.snapshotExists(rootSnapshotId))) {
    ({ rootSnapshotId } = await resolveRootSnapshot({
      search: run,
      manager: options.manager,
      rootState,
      uploadExcludes,
      artifacts,
      runId: options.groupId,
    }));
  }
  const createdAt = existingManifest?.createdAt ?? nowIso();
  await writeJson(
    artifacts.runPath,
    groupManifest(options, run.task, rootSnapshotId, initialCandidates, createdAt),
  );

  const storedResults = await Promise.all(
    Array.from({ length: options.trajectoryCount }, async (_, index) =>
      await readStoredGrpoTrajectoryResult(options.outDir, trajectoryId(index)),
    ),
  );
  const priorResults = storedResults.map((result) =>
    result?.record.testsPassed === true || result?.record.testsPassed === false
      ? result
      : undefined,
  );
  const resumableResults = await Promise.all(
    storedResults.map(async (result, index) =>
      priorResults[index] === undefined
        ? await resumableTrajectoryResult(result, run.maxTurns, options.manager)
        : undefined,
    ),
  );
  const decisionResults = priorResults.map((result, index) =>
    result ?? resumableResults[index],
  );
  const selectors = await Promise.all(
    Array.from({ length: options.trajectoryCount }, async (_, index) => {
      const id = trajectoryId(index);
      const existingResult = decisionResults[index];
      const existingDecisions = existingResult === undefined
        ? undefined
        : (await readRecordedDecisions(artifacts.artifactsRoot, id)).slice(
            0,
            existingResult.record.turns,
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
  await assertResumePolicyVersion(options.policyClient, selectors, decisionResults);
  const results = await mapWithConcurrency(
    selectors,
    options.trajectoryConcurrency,
    async (selector, index) => {
      const prior = priorResults[index];
      if (prior !== undefined) return prior;
      const resumable = resumableResults[index];
      const continuation = await runTrajectory({
        manager: options.manager,
        runId: options.groupId,
        search: run,
        trajectoryId: trajectoryId(index),
        policy: "grpo",
        start: resumable === undefined
          ? { snapshotId: rootSnapshotId, depth: 0 }
          : {
              snapshotId: resumable.record.finalSnapshotId,
              depth: resumable.record.turns,
            },
        modelForTurn: async (turnIndex, state) => await selector.modelForTurn(turnIndex, state),
        bestModel: recordModel,
        artifactsRoot: artifacts.artifactsRoot,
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
  const completed = requireAllResults(results);
  await writeTrajectoryArtifacts(artifacts, completed);
  const preferredModels = new Set(options.preferredModels ?? []);
  const outcomes = completed.map((result, index) => {
    if (result.record.testsPassed === undefined) {
      throw new Error(
        `GRPO trajectory ${result.record.trajectoryId} has no trusted verifier outcome (${result.record.status})`,
      );
    }
    return {
      trajectoryId: result.record.trajectoryId,
      testsPassed: result.record.testsPassed,
      costUsd: trajectoryCostUsd(result.steps.map((step) => step.turn)),
      ...((options.preferenceBonusWeight ?? 0) === 0
        ? {}
        : {
            preferredActionShare:
              selectors[index]!.decisions.filter((decision) =>
                preferredModels.has(decision.candidate.model)
              ).length / selectors[index]!.decisions.length,
          }),
    };
  });
  const policyVersions = new Set(selectors.map((selector) => selector.expectedPolicyVersion()));
  if (policyVersions.size !== 1) {
    throw new Error(`GRPO group mixed policy versions: ${[...policyVersions].join(", ")}`);
  }
  const policyVersion = [...policyVersions][0] as number;
  const shouldUpdatePolicy = options.updatePolicy ?? true;
  const rewardGroup = shouldUpdatePolicy
    ? buildGrpoRewardGroup({
        outcomes,
        ...(options.preferenceBonusWeight === undefined
          ? {}
          : { preferenceBonusWeight: options.preferenceBonusWeight }),
      })
    : null;
  let policyUpdate: GrpoPolicyUpdateResult | null = null;
  if (rewardGroup !== null) {
    const decisions = updateDecisions(selectors, rewardGroup);
    const updateRequest = {
      schemaVersion: 1,
      kind: "grpo_policy_update_request",
      updateId: options.groupId,
      policyVersion,
      decisions,
    };
    await writeTextAtomically(
      join(options.outDir, "policy-update-request.json"),
      `${JSON.stringify(updateRequest, null, 2)}\n`,
    );
    policyUpdate = rewardGroup.hasLearningSignal
      ? await recoverGrpoPolicyUpdate({
          outDir: options.outDir,
          groupId: options.groupId,
          policyVersion,
          decisions,
          policyClient: options.policyClient,
        })
      : null;
  }
  const result: GrpoGroupResult = {
    schemaVersion: 1,
    kind: "grpo_group_result",
    groupId: options.groupId,
    taskId: run.task.taskId,
    groupSeed: options.evalPermutation.seed,
    trajectoryCount: options.trajectoryCount,
    policyVersion,
    nextPolicyVersion: policyUpdate?.policyVersion ?? policyVersion,
    totalCostUsd: outcomes.reduce((total, trajectory) => total + trajectory.costUsd, 0),
    rewardGroup,
    policyUpdate,
    createdAt: nowIso(),
  };
  await writeTextAtomically(
    join(options.outDir, "group-result.json"),
    `${JSON.stringify(result, null, 2)}\n`,
  );
  return result;
}

export async function recoverGrpoPolicyUpdate(args: {
  outDir: string;
  groupId: string;
  policyVersion: number;
  decisions: GrpoPolicyUpdateDecision[];
  policyClient: GrpoPolicyClient;
}): Promise<GrpoPolicyUpdateResult> {
  const receiptPath = join(args.outDir, "policy-update-result.json");
  if (await pathExists(receiptPath)) {
    const receipt = jsonRecord(
      await readJson(receiptPath),
      `GRPO policy update receipt ${receiptPath}`,
    );
    if (
      receipt["schemaVersion"] !== 1 ||
      receipt["kind"] !== "grpo_policy_update_receipt" ||
      receipt["updateId"] !== args.groupId
    ) {
      throw new Error(`Invalid GRPO policy update receipt: ${receiptPath}`);
    }
    return checkedPolicyUpdateResult(receipt["result"], args);
  }

  const health = await args.policyClient.health();
  let result: GrpoPolicyUpdateResult;
  if (health.lastAppliedUpdate?.updateId === args.groupId) {
    result = checkedPolicyUpdateResult(health.lastAppliedUpdate.result, args);
  } else {
    if (health.policyVersion !== args.policyVersion) {
      throw new Error(
        `Cannot recover GRPO update ${args.groupId}: recorded policy version is ${args.policyVersion}, server is ${health.policyVersion}`,
      );
    }
    result = checkedPolicyUpdateResult(
      await args.policyClient.update({
        updateId: args.groupId,
        policyVersion: args.policyVersion,
        decisions: args.decisions,
      }),
      args,
    );
  }
  await writeTextAtomically(
    receiptPath,
    `${JSON.stringify({
      schemaVersion: 1,
      kind: "grpo_policy_update_receipt",
      updateId: args.groupId,
      result,
    }, null, 2)}\n`,
  );
  return result;
}

function checkedPolicyUpdateResult(
  value: unknown,
  expected: { groupId: string; policyVersion: number },
): GrpoPolicyUpdateResult {
  const result = parseGrpoPolicyUpdateResult(
    value,
    `GRPO policy update ${expected.groupId}`,
  );
  if (
    result.previousPolicyVersion !== expected.policyVersion ||
    result.policyVersion !== expected.policyVersion + 1
  ) {
    throw new Error(
      `GRPO policy update ${expected.groupId} returned version ${result.previousPolicyVersion} -> ${result.policyVersion}, expected ${expected.policyVersion} -> ${expected.policyVersion + 1}`,
    );
  }
  return result;
}

async function assertResumePolicyVersion(
  policyClient: GrpoPolicyClient,
  selectors: readonly GrpoTrajectoryTurnSelector[],
  priorResults: readonly (RunTrajectoryResult | undefined)[],
): Promise<void> {
  if (priorResults.every((result) => result !== undefined)) return;
  const existingVersions = new Set(
    selectors
      .filter((_, index) => priorResults[index] !== undefined)
      .map((selector) => selector.expectedPolicyVersion()),
  );
  if (existingVersions.size > 1) {
    throw new Error(
      `GRPO partial group has mixed recorded policy versions: ${[...existingVersions].join(", ")}`,
    );
  }
  const expected = [...existingVersions][0];
  if (expected === undefined) return;
  const health = await policyClient.health();
  if (health.policyVersion !== expected) {
    throw new Error(
      `Cannot resume GRPO group: recorded policy version is ${expected}, server is ${health.policyVersion}`,
    );
  }
}

interface GrpoGroupManifest {
  schemaVersion: 1;
  kind: "grpo_group_manifest";
  groupId: string;
  task: SandboxRunOptions["task"];
  groupSeed: number;
  trajectoryCount: number;
  trajectoryConcurrency: number;
  updatePolicy: boolean;
  preferenceBonusWeight: number;
  preferredModels: string[];
  routerHistoryCharBudget: number | null;
  rootSnapshotId: string;
  initialCandidates: Array<{ model: string; reasoningEffort: string }>;
  evalPermutation: GrpoEvalPermutation;
  createdAt: string;
}

function groupManifest(
  options: {
    groupId: string;
    evalPermutation: GrpoEvalPermutation;
    trajectoryCount: number;
    trajectoryConcurrency: number;
    updatePolicy?: boolean;
    preferenceBonusWeight?: number;
    preferredModels?: string[];
    routerHistoryCharBudget?: number;
  },
  task: SandboxRunOptions["task"],
  rootSnapshotId: string,
  initialCandidates: Array<{ model: string; reasoningEffort: string }>,
  createdAt: string,
): GrpoGroupManifest {
  return {
    schemaVersion: 1,
    kind: "grpo_group_manifest",
    groupId: options.groupId,
    task,
    groupSeed: options.evalPermutation.seed,
    trajectoryCount: options.trajectoryCount,
    trajectoryConcurrency: options.trajectoryConcurrency,
    updatePolicy: options.updatePolicy ?? true,
    preferenceBonusWeight: options.preferenceBonusWeight ?? 0,
    preferredModels: options.preferredModels ?? [],
    routerHistoryCharBudget: options.routerHistoryCharBudget ?? null,
    rootSnapshotId,
    initialCandidates,
    evalPermutation: options.evalPermutation,
    createdAt,
  };
}

async function readCompletedGroup(
  outDir: string,
  groupId: string,
): Promise<GrpoGroupResult | undefined> {
  const path = join(outDir, "group-result.json");
  if (!(await pathExists(path))) return undefined;
  const parsed = jsonRecord(await readJson(path), `GRPO group result ${path}`);
  if (parsed["schemaVersion"] !== 1 || parsed["kind"] !== "grpo_group_result") {
    throw new Error(`Invalid completed GRPO group result: ${path}`);
  }
  if (parsed["groupId"] !== groupId) {
    throw new Error(`GRPO group result ${path} belongs to ${String(parsed["groupId"])}, not ${groupId}`);
  }
  return parsed as GrpoGroupResult;
}

async function readManifest(
  path: string,
  options: {
    groupId: string;
    evalPermutation: GrpoEvalPermutation;
    trajectoryCount: number;
    updatePolicy?: boolean;
    preferenceBonusWeight?: number;
    preferredModels?: string[];
    routerHistoryCharBudget?: number;
  },
  taskId: string,
  initialCandidates: Array<{ model: string; reasoningEffort: string }>,
): Promise<GrpoGroupManifest> {
  const parsed = jsonRecord(await readJson(path), `GRPO group manifest ${path}`);
  const task = jsonRecord(parsed["task"], `GRPO group manifest task ${path}`);
  if (
    parsed["schemaVersion"] !== 1 ||
    parsed["kind"] !== "grpo_group_manifest" ||
    parsed["groupId"] !== options.groupId ||
    task["taskId"] !== taskId ||
    parsed["trajectoryCount"] !== options.trajectoryCount ||
    (parsed["updatePolicy"] ?? true) !== (options.updatePolicy ?? true) ||
    (parsed["preferenceBonusWeight"] ?? 0) !== (options.preferenceBonusWeight ?? 0) ||
    JSON.stringify(parsed["preferredModels"] ?? []) !== JSON.stringify(options.preferredModels ?? []) ||
    (parsed["routerHistoryCharBudget"] ?? null) !== (options.routerHistoryCharBudget ?? null) ||
    JSON.stringify(parsed["initialCandidates"]) !== JSON.stringify(initialCandidates) ||
    JSON.stringify(parsed["evalPermutation"]) !== JSON.stringify(options.evalPermutation)
  ) {
    throw new Error(`Existing GRPO group manifest does not match requested group: ${path}`);
  }
  if (typeof parsed["rootSnapshotId"] !== "string" || typeof parsed["createdAt"] !== "string") {
    throw new Error(`Existing GRPO group manifest is missing resume fields: ${path}`);
  }
  return parsed as unknown as GrpoGroupManifest;
}

export async function readReusableGrpoTrajectoryResult(
  outDir: string,
  trajectoryId: string,
): Promise<RunTrajectoryResult | undefined> {
  const parsed = await readStoredGrpoTrajectoryResult(outDir, trajectoryId);
  if (parsed?.record.testsPassed !== true && parsed?.record.testsPassed !== false) {
    return undefined;
  }
  return parsed;
}

async function readStoredGrpoTrajectoryResult(
  outDir: string,
  trajectoryId: string,
): Promise<RunTrajectoryResult | undefined> {
  const path = join(outDir, "trajectory-results", `${trajectoryId}.json`);
  if (!(await pathExists(path))) return undefined;
  const parsed = jsonRecord(await readJson(path), `GRPO trajectory result ${path}`);
  const record = jsonRecord(parsed["record"], `GRPO trajectory record ${path}`);
  if (record["trajectoryId"] !== trajectoryId || !Array.isArray(parsed["steps"])) {
    throw new Error(`Invalid GRPO trajectory result: ${path}`);
  }
  return parsed as unknown as RunTrajectoryResult;
}

async function resumableTrajectoryResult(
  result: RunTrajectoryResult | undefined,
  maxTurns: number,
  manager: TreeSearchSandboxManager,
): Promise<RunTrajectoryResult | undefined> {
  if (
    result === undefined ||
    (result.record.status !== "turn_error" && result.record.status !== "model_error") ||
    result.record.turns <= 0 ||
    result.record.turns >= maxTurns ||
    result.steps.length !== result.record.turns
  ) {
    return undefined;
  }
  return await manager.snapshotExists(result.record.finalSnapshotId)
    ? result
    : undefined;
}

export function combineTrajectoryContinuation(
  prior: RunTrajectoryResult,
  continuation: RunTrajectoryResult,
): RunTrajectoryResult {
  if (
    prior.record.trajectoryId !== continuation.record.trajectoryId ||
    prior.record.finalSnapshotId !== continuation.record.startSnapshotId
  ) {
    throw new Error("GRPO trajectory continuation does not match its prior result");
  }
  return {
    record: {
      ...continuation.record,
      startSnapshotId: prior.record.startSnapshotId,
      turns: prior.record.turns + continuation.record.turns,
      modelCalls: prior.record.modelCalls + continuation.record.modelCalls,
      durationMs: prior.record.durationMs + continuation.record.durationMs,
    },
    preTurnSnapshots: [...prior.preTurnSnapshots, ...continuation.preTurnSnapshots],
    steps: [...prior.steps, ...continuation.steps],
    turnCount: prior.turnCount + continuation.turnCount,
    firstTurnModelCallStatus:
      prior.firstTurnModelCallStatus ?? continuation.firstTurnModelCallStatus,
  };
}

async function readRecordedDecisions(
  artifactsRoot: string,
  trajectoryId: string,
): Promise<GrpoTurnDecision[]> {
  const decisions: GrpoTurnDecision[] = [];
  for (let turnIndex = 0; ; turnIndex += 1) {
    const path = join(
      artifactsRoot,
      trajectoryId,
      `turn-${String(turnIndex + 1).padStart(3, "0")}`,
      "routing-decision.json",
    );
    if (!(await pathExists(path))) break;
    const parsed = jsonRecord(await readJson(path), `GRPO routing decision ${path}`);
    if (
      parsed["schemaVersion"] !== 1 ||
      parsed["kind"] !== "grpo_turn_decision" ||
      parsed["trajectoryId"] !== trajectoryId ||
      parsed["turnIndex"] !== turnIndex
    ) {
      throw new Error(`Invalid GRPO routing decision: ${path}`);
    }
    decisions.push(parsed as GrpoTurnDecision);
  }
  if (decisions.length === 0) {
    throw new Error(`Completed GRPO trajectory ${trajectoryId} has no recorded policy decisions`);
  }
  return decisions;
}

async function readJson(path: string): Promise<unknown> {
  return JSON.parse(await readFile(path, "utf8")) as unknown;
}

function jsonRecord(value: unknown, label: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new Error(`${label} must be an object`);
  }
  return value as Record<string, unknown>;
}

function updateDecisions(
  selectors: readonly GrpoTrajectoryTurnSelector[],
  rewardGroup: GrpoRewardGroup,
): GrpoPolicyUpdateDecision[] {
  const rewardByTrajectory = new Map(
    rewardGroup.trajectories.map((trajectory) => [trajectory.trajectoryId, trajectory]),
  );
  return selectors.flatMap((selector) => {
    if (selector.decisions.length === 0) {
      throw new Error("GRPO trajectory completed without a routing decision");
    }
    const trajectoryId = selector.decisions[0]?.trajectoryId as string;
    const reward = rewardByTrajectory.get(trajectoryId);
    if (reward === undefined) throw new Error(`Missing GRPO reward for ${trajectoryId}`);
    const weight = 1 / selector.decisions.length;
    return selector.decisions.map((decision) => {
      const messages = decision.anonymousState.selectorRequest["messages"];
      if (!Array.isArray(messages)) throw new Error("GRPO decision selector messages are missing");
      return {
        messages: messages as JsonObject[],
        actions: decision.anonymousState.actionPermutation.slots.map((slot) => slot.action),
        completionTokenIds: decision.sample.completionTokenIds,
        oldTokenLogprobs: decision.sample.tokenLogprobs,
        advantage: reward.advantage,
        weight,
      };
    });
  });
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

function requireAllResults(
  results: Array<RunTrajectoryResult | undefined>,
): RunTrajectoryResult[] {
  if (results.some((result) => result === undefined)) {
    throw new Error("GRPO group did not produce every trajectory result");
  }
  return results as RunTrajectoryResult[];
}

function validateOptions(options: {
  groupId: string;
  trajectoryCount: number;
  trajectoryConcurrency: number;
  updatePolicy?: boolean;
  preferenceBonusWeight?: number;
  preferredModels?: string[];
  routerHistoryCharBudget?: number;
}): void {
  if (options.groupId.length === 0) throw new Error("GRPO group id must not be empty");
  const minimumTrajectoryCount = (options.updatePolicy ?? true) ? 2 : 1;
  if (!Number.isInteger(options.trajectoryCount) || options.trajectoryCount < minimumTrajectoryCount) {
    throw new Error(
      `GRPO trajectory count must be an integer of at least ${minimumTrajectoryCount}`,
    );
  }
  const preferenceBonusWeight = options.preferenceBonusWeight ?? 0;
  if (!Number.isFinite(preferenceBonusWeight) || preferenceBonusWeight < 0 || preferenceBonusWeight >= 0.95) {
    throw new Error("GRPO preference bonus weight must be finite and in [0, 0.95)");
  }
  if (preferenceBonusWeight > 0 && (options.preferredModels?.length ?? 0) === 0) {
    throw new Error("GRPO preference bonus requires at least one preferred model");
  }
  if (
    options.routerHistoryCharBudget !== undefined &&
    (!Number.isSafeInteger(options.routerHistoryCharBudget) || options.routerHistoryCharBudget < 512)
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

async function pathExists(path: string): Promise<boolean> {
  try {
    await access(path);
    return true;
  } catch (error) {
    if (
      typeof error === "object" &&
      error !== null &&
      "code" in error &&
      error.code === "ENOENT"
    ) {
      return false;
    }
    throw error;
  }
}
