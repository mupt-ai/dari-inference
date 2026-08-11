import { readdir } from "node:fs/promises";
import { join } from "node:path";

import type { RunTrajectoryResult } from "../agent/trajectoryTypes.js";
import type { SandboxRunOptions } from "../agent/types.js";
import type { TrajectoryRunManager } from "../sandbox/runtime.js";
import { pathExists, readJson } from "../storage/json.js";
import type { JsonObject } from "../types.js";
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
  // Leased runs record a decision only at each commitment's anchor turn, so
  // the turn directories with decisions are sparse; scan instead of walking
  // consecutive turn numbers.
  const trajectoryDir = join(artifactsRoot, trajectoryId);
  let entries: string[] = [];
  try {
    entries = await readdir(trajectoryDir);
  } catch {
    entries = [];
  }
  const decisions: GrpoTurnDecision[] = [];
  for (const entry of entries) {
    const match = /^turn-(\d+)$/.exec(entry);
    if (match === null) continue;
    const path = join(trajectoryDir, entry, "routing-decision.json");
    if (!(await pathExists(path))) continue;
    const decision = await readJson<GrpoTurnDecision>(path);
    if (
      decision.schemaVersion !== 1 ||
      decision.kind !== "grpo_turn_decision" ||
      decision.trajectoryId !== trajectoryId ||
      decision.turnIndex !== Number(match[1]) - 1
    ) {
      throw new Error(`Invalid GRPO routing decision: ${path}`);
    }
    decisions.push(decision);
  }
  decisions.sort((left, right) => left.turnIndex - right.turnIndex);
  if (decisions.length === 0) {
    throw new Error(`Completed GRPO trajectory ${trajectoryId} has no recorded policy decisions`);
  }
  return decisions;
}

// Each decision must start where the previous commitment ended or the replay
// has a hole. Callers filter to the turns they will actually replay before
// asserting, so stale artifacts beyond that window cannot block a resume.
export function assertContiguousDecisions(
  decisions: GrpoTurnDecision[],
  trajectoryId: string,
): void {
  let expectedTurnIndex = 0;
  for (const decision of decisions) {
    if (decision.turnIndex !== expectedTurnIndex) {
      throw new Error(
        `GRPO trajectory ${trajectoryId} decision at turn index ${decision.turnIndex} ` +
          `does not continue the previous commitment (expected ${expectedTurnIndex})`,
      );
    }
    expectedTurnIndex = decision.turnIndex + (decision.leaseTurns ?? 1);
  }
}

// The latest lag-captured observation stashed after the given decision, so a
// resumed trajectory's post-lease policy call keeps training's information
// set. Returns undefined when no stash survived (the decision then falls back
// to its own turn's state, as before persistence existed).
export async function readLeaseObservation(
  artifactsRoot: string,
  trajectoryId: string,
  afterTurnIndex: number,
  forTurn: number,
): Promise<JsonObject | undefined> {
  const trajectoryDir = join(artifactsRoot, trajectoryId);
  let entries: string[] = [];
  try {
    entries = await readdir(trajectoryDir);
  } catch {
    return undefined;
  }
  let latest: { turnIndex: number; state: JsonObject } | undefined;
  for (const entry of entries) {
    if (!/^turn-\d+$/.test(entry)) continue;
    const path = join(trajectoryDir, entry, "lease-observation.json");
    if (!(await pathExists(path))) continue;
    const observation = await readJson<{
      schemaVersion: number;
      kind: string;
      trajectoryId: string;
      turnIndex: number;
      forTurn?: number;
      state: JsonObject;
    }>(path);
    // Leftover artifacts from earlier attempts or later anchors must not win:
    // the observation is only valid for the exact decision turn it was
    // captured for.
    if (
      observation.schemaVersion !== 1 ||
      observation.kind !== "grpo_lease_observation" ||
      observation.trajectoryId !== trajectoryId ||
      observation.turnIndex <= afterTurnIndex ||
      observation.forTurn !== forTurn
    ) {
      continue;
    }
    if (latest === undefined || observation.turnIndex > latest.turnIndex) {
      latest = { turnIndex: observation.turnIndex, state: observation.state };
    }
  }
  return latest?.state;
}

// The warm prefix chain a resumed selector starts from; undefined when the
// trajectory predates chain persistence.
export async function readPrefixHits(
  artifactsRoot: string,
  trajectoryId: string,
): Promise<
  { hits: JsonObject[]; lastServedCandidate: JsonObject | null } | undefined
> {
  const path = join(artifactsRoot, trajectoryId, "prefix-hits.json");
  if (!(await pathExists(path))) return undefined;
  const stored = await readJson<{
    schemaVersion: number;
    kind: string;
    trajectoryId: string;
    hits: JsonObject[];
    lastServedCandidate?: JsonObject | null;
  }>(path);
  if (
    stored.schemaVersion !== 1 ||
    stored.kind !== "grpo_prefix_hits" ||
    stored.trajectoryId !== trajectoryId ||
    !Array.isArray(stored.hits)
  ) {
    throw new Error(`Invalid GRPO prefix-hit artifact: ${path}`);
  }
  return { hits: stored.hits, lastServedCandidate: stored.lastServedCandidate ?? null };
}

// Turns covered by a decision list: each decision commits from its anchor
// through its lease (one turn when the run routes per turn).
export function recordedDecisionTurnCoverage(decisions: GrpoTurnDecision[]): number {
  const last = decisions[decisions.length - 1];
  return last === undefined ? 0 : last.turnIndex + (last.leaseTurns ?? 1);
}
