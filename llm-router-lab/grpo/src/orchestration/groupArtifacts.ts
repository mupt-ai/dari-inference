import { join } from "node:path";

import type { RunTrajectoryResult } from "../agent/trajectoryTypes.js";
import type { SandboxRunOptions } from "../agent/types.js";
import type { TrajectoryRunManager } from "../sandbox/runtime.js";
import { pathExists, readJson } from "../storage/json.js";
import type { GrpoCandidateCoverageAudit } from "./candidateCoverage.js";
import type { GrpoEvalPermutation } from "./evalPermutation.js";
import type { GrpoGroupResult, RunGrpoTaskGroupOptions } from "./groupTypes.js";
import type { GrpoTurnDecision } from "./turnSelector.js";

export interface GrpoGroupManifestSpec {
  schemaVersion: 2;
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
  initialCandidates: Array<{ model: string; reasoningEffort: string }>;
  candidateEvalCoverage: GrpoCandidateCoverageAudit;
  evalPermutation: GrpoEvalPermutation;
}

export interface GrpoGroupManifest extends GrpoGroupManifestSpec {
  rootSnapshotId: string;
  createdAt: string;
}

export function createGroupManifestSpec(
  options: RunGrpoTaskGroupOptions,
  task: SandboxRunOptions["task"],
  initialCandidates: Array<{ model: string; reasoningEffort: string }>,
  candidateEvalCoverage: GrpoCandidateCoverageAudit,
): GrpoGroupManifestSpec {
  return {
    schemaVersion: 2,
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
    initialCandidates,
    candidateEvalCoverage,
    evalPermutation: options.evalPermutation,
  };
}

export async function readCompletedGroup(
  outDir: string,
  groupId: string,
): Promise<GrpoGroupResult | undefined> {
  const path = join(outDir, "group-result.json");
  if (!(await pathExists(path))) return undefined;
  const result = await readJson<GrpoGroupResult>(path);
  if (result.schemaVersion !== 1 || result.kind !== "grpo_group_result") {
    throw new Error(`Invalid completed GRPO group result: ${path}`);
  }
  if (result.groupId !== groupId) {
    throw new Error(`GRPO group result ${path} belongs to ${result.groupId}, not ${groupId}`);
  }
  return result;
}

export async function readGroupManifest(
  path: string,
  expected: GrpoGroupManifestSpec,
): Promise<GrpoGroupManifest> {
  const manifest = await readJson<GrpoGroupManifest>(path);
  const { rootSnapshotId, createdAt, ...spec } = manifest;
  if (
    JSON.stringify(spec) !== JSON.stringify(expected) ||
    typeof rootSnapshotId !== "string" ||
    typeof createdAt !== "string"
  ) {
    throw new Error(`Existing GRPO group manifest does not match requested group: ${path}`);
  }
  return manifest;
}

export async function readReusableGrpoTrajectoryResult(
  outDir: string,
  trajectoryId: string,
): Promise<RunTrajectoryResult | undefined> {
  const result = await readStoredTrajectoryResult(outDir, trajectoryId);
  return result?.record.testsPassed === true || result?.record.testsPassed === false
    ? result
    : undefined;
}

export async function readStoredTrajectoryResult(
  outDir: string,
  trajectoryId: string,
): Promise<RunTrajectoryResult | undefined> {
  const path = join(outDir, "trajectory-results", `${trajectoryId}.json`);
  if (!(await pathExists(path))) return undefined;
  const result = await readJson<RunTrajectoryResult>(path);
  if (
    result.record.trajectoryId !== trajectoryId ||
    !Array.isArray(result.steps)
  ) {
    throw new Error(`Invalid GRPO trajectory result: ${path}`);
  }
  return result;
}

export async function resumableTrajectoryResult(
  result: RunTrajectoryResult | undefined,
  maxTurns: number,
  manager: TrajectoryRunManager,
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

export async function readRecordedDecisions(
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
    const decision = await readJson<GrpoTurnDecision>(path);
    if (
      decision.schemaVersion !== 1 ||
      decision.kind !== "grpo_turn_decision" ||
      decision.trajectoryId !== trajectoryId ||
      decision.turnIndex !== turnIndex
    ) {
      throw new Error(`Invalid GRPO routing decision: ${path}`);
    }
    decisions.push(decision);
  }
  if (decisions.length === 0) {
    throw new Error(`Completed GRPO trajectory ${trajectoryId} has no recorded policy decisions`);
  }
  return decisions;
}
