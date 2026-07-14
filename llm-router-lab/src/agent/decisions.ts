import { sameModel } from "./modelIdentity.js";
import { compactModelName, relativeContextPath } from "./treeArtifacts.js";
import type { ModelRef, TaskRef } from "../types.js";
import type {
  SandboxDecisionCandidate,
  SandboxDecisionLabel,
  SandboxDecisionPathOutcome,
  SandboxDecisionRecord,
} from "./types.js";

const UNRESOLVED_OUTCOME_STATUSES = new Set(["model_error", "test_error"]);

export function branchPathId(turn: number, model: ModelRef): string {
  return `branch-turn-${String(turn).padStart(3, "0")}--${compactModelName(model)}`;
}

export function decisionId(taskId: string, turn: number): string {
  return `${taskId}--turn-${String(turn).padStart(3, "0")}`;
}

export interface BuildDecisionRecordsOptions {
  task: TaskRef;
  /** Weak-to-strong candidate order; the baseline best model must be included. */
  models: ModelRef[];
  bestModel: ModelRef;
  /** Baseline turn numbers (1-based) that have decision candidates. */
  decisionTurns: Iterable<number>;
  /** Outcomes for every known path row, keyed by pathId. */
  pathOutcomes: ReadonlyMap<string, SandboxDecisionPathOutcome>;
}

export function buildDecisionRecords(options: BuildDecisionRecordsOptions): SandboxDecisionRecord[] {
  const turns = [...new Set(options.decisionTurns)].sort((left, right) => left - right);
  return turns.map((turn) => {
    const candidates: SandboxDecisionCandidate[] = options.models.map((model) => ({
      model,
      pathId: sameModel(model, options.bestModel) ? "baseline" : branchPathId(turn, model),
    }));
    return {
      schemaVersion: 1,
      kind: "router_decision",
      decisionId: decisionId(options.task.taskId, turn),
      taskId: options.task.taskId,
      pathId: "baseline",
      turn,
      contextPath: relativeContextPath("baseline", turn),
      rolloutPolicy: "suffix_owner",
      candidates,
      label: decisionLabel(candidates, options.pathOutcomes),
    };
  });
}

export function decisionLabel(
  candidates: SandboxDecisionCandidate[],
  pathOutcomes: ReadonlyMap<string, SandboxDecisionPathOutcome>,
): SandboxDecisionLabel {
  const states = candidates.map((candidate) => ({ candidate, outcome: pathOutcomes.get(candidate.pathId) }));
  const hasMissingCandidate = states.some((state) => state.outcome === undefined);
  const hasUnresolvedOutcome = states.some((state) => state.outcome !== undefined && isUnresolvedOutcome(state.outcome));
  const passingModels = states.filter((state) => state.outcome?.test?.passed === true).map((state) => state.candidate.model);
  const failingModels = states
    .filter((state) => state.outcome !== undefined && !isUnresolvedOutcome(state.outcome) && state.outcome.test?.passed === false)
    .map((state) => state.candidate.model);

  if (hasMissingCandidate || (passingModels.length === 0 && hasUnresolvedOutcome)) {
    return { labelStatus: "incomplete", passingModels, failingModels };
  }
  if (passingModels.length === 0) {
    return { labelStatus: "all_failed", passingModels, failingModels };
  }
  return {
    labelStatus: "usable",
    passingModels,
    failingModels,
    preferredModel: passingModels[0],
    preferenceRule: "first_passing_model_order",
  };
}

function isUnresolvedOutcome(outcome: SandboxDecisionPathOutcome): boolean {
  if (typeof outcome.status === "string" && UNRESOLVED_OUTCOME_STATUSES.has(outcome.status)) return true;
  // A path row without a recorded verifier boolean cannot prove pass or fail.
  return typeof outcome.test?.passed !== "boolean";
}
