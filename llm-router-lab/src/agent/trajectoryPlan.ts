import { hashJson } from "../utils/hash.js";
import type { ModelRef, TaskRef } from "../types.js";
import type { SnapshotRef } from "./trajectoryTypes.js";
import { sameModel } from "./modelIdentity.js";
import { branchPathId } from "./decisions.js";

export interface ForkPlan {
  turnIndex: number;
  parent: SnapshotRef;
  model: ModelRef;
  trajectoryId: string;
}

export function normalizeModels(bestModel: ModelRef, models: ModelRef[]): ModelRef[] {
  const normalized: ModelRef[] = [];
  for (const model of [...models, bestModel]) {
    if (!normalized.some((existing) => sameModel(existing, model))) normalized.push(model);
  }
  return normalized;
}

export function nonBestModels(models: ModelRef[], bestModel: ModelRef): ModelRef[] {
  return models.filter((model) => !sameModel(model, bestModel));
}

export function sampledForkTurnIndices(options: {
  task: TaskRef;
  message: string;
  preTurnSnapshots: SnapshotRef[];
  samplePct: number;
}): Set<number> {
  return new Set(
    options.preTurnSnapshots
      .map((_, turnIndex) => turnIndex)
      .filter((turnIndex) => shouldSampleForkTurn({ task: options.task, message: options.message, turnIndex, samplePct: options.samplePct })),
  );
}

export function buildForkPlans(options: {
  preTurnSnapshots: SnapshotRef[];
  sampledTurnIndices: ReadonlySet<number>;
  models: ModelRef[];
}): ForkPlan[] {
  return options.preTurnSnapshots.flatMap((parent, turnIndex) => {
    if (!options.sampledTurnIndices.has(turnIndex)) return [];
    return options.models.map((model) => ({
      turnIndex,
      parent,
      model,
      trajectoryId: branchPathId(turnIndex + 1, model),
    }));
  });
}

export function shouldSampleForkTurn(options: { task: TaskRef; message: string; turnIndex: number; samplePct: number }): boolean {
  if (options.samplePct <= 0) return false;
  if (options.samplePct >= 100) return true;
  const hash = hashJson({
    schemaVersion: 1,
    kind: "sandbox_substitution_turn_sample",
    task: options.task,
    message: options.message,
    turnIndex: options.turnIndex,
  });
  const hex = hash.startsWith("sha256:") ? hash.slice("sha256:".length) : hash;
  const bucket = (Number.parseInt(hex.slice(0, 8), 16) / 0x100000000) * 100;
  return bucket < options.samplePct;
}
