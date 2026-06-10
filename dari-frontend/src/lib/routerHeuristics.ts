import type { RouterHeuristicConfig } from "@/lib/auth";

export type HeuristicFormState = {
  performanceWeight: string;
  evalWeights: Record<string, string>;
};

export const DEFAULT_PERFORMANCE_WEIGHT = 0.7;
const DEFAULT_EVAL_WEIGHT = 1;

export function defaultHeuristicFormState(): HeuristicFormState {
  return {
    performanceWeight: String(DEFAULT_PERFORMANCE_WEIGHT),
    evalWeights: {},
  };
}

export function heuristicFormStateFromConfig(
  config: RouterHeuristicConfig | null
): HeuristicFormState {
  if (!config) return defaultHeuristicFormState();
  return {
    performanceWeight: String(config.performance_weight),
    evalWeights: Object.fromEntries(
      Object.entries(config.eval_weights).map(([evalId, weight]) => [
        evalId,
        String(weight),
      ])
    ),
  };
}

export function rawEvalWeight(state: HeuristicFormState, evalId: string): string {
  return state.evalWeights[evalId] ?? String(DEFAULT_EVAL_WEIGHT);
}

export function normalizedEvalWeights(
  state: HeuristicFormState,
  evalIds: string[]
): Record<string, number> | null {
  let total = 0;
  const raw: Record<string, number> = {};
  for (const evalId of evalIds) {
    const weight = parseWeight(rawEvalWeight(state, evalId));
    if (weight === null || weight < 0) return null;
    raw[evalId] = weight;
    total += weight;
  }
  if (total <= 0) return null;
  return Object.fromEntries(
    evalIds.map((evalId) => [evalId, round6(raw[evalId] / total)])
  );
}

export function validateHeuristicForm(
  state: HeuristicFormState,
  evalIds: string[]
): string | null {
  const performanceWeight = parseWeight(state.performanceWeight);
  if (performanceWeight === null || performanceWeight < 0 || performanceWeight > 1) {
    return "Performance share must be between 0% and 100%.";
  }
  for (const evalId of evalIds) {
    const weight = parseWeight(rawEvalWeight(state, evalId));
    if (weight === null || weight < 0) {
      return "Eval weights must be numbers of 0 or more.";
    }
  }
  if (performanceWeight > 0) {
    if (evalIds.length === 0) {
      return "Heuristic performance scoring needs at least one imported eval. Import an eval or set the performance share to 0%.";
    }
    if (normalizedEvalWeights(state, evalIds) === null) {
      return "Give at least one imported eval a weight above 0.";
    }
  }
  return null;
}

export function buildHeuristicConfig(
  state: HeuristicFormState,
  evalIds: string[]
): RouterHeuristicConfig | null {
  if (validateHeuristicForm(state, evalIds) !== null) return null;
  const performanceWeight = parseWeight(state.performanceWeight) ?? 0;
  const evalWeights =
    performanceWeight > 0 ? normalizedEvalWeights(state, evalIds) : {};
  if (evalWeights === null) return null;
  return {
    performance_weight: round6(performanceWeight),
    price_weight: round6(1 - performanceWeight),
    eval_weights: evalWeights,
  };
}

export function heuristicConfigsEqual(
  left: RouterHeuristicConfig | null,
  right: RouterHeuristicConfig | null
): boolean {
  if (left === null || right === null) return left === right;
  const leftEvalIds = Object.keys(left.eval_weights).sort();
  const rightEvalIds = Object.keys(right.eval_weights).sort();
  return (
    nearlyEqual(left.performance_weight, right.performance_weight) &&
    nearlyEqual(left.price_weight, right.price_weight) &&
    leftEvalIds.length === rightEvalIds.length &&
    leftEvalIds.every(
      (evalId, index) =>
        evalId === rightEvalIds[index] &&
        nearlyEqual(left.eval_weights[evalId], right.eval_weights[evalId])
    )
  );
}

function parseWeight(value: string): number | null {
  const trimmed = value.trim();
  if (trimmed === "") return null;
  const parsed = Number(trimmed);
  return Number.isFinite(parsed) ? parsed : null;
}

function round6(value: number): number {
  return Math.round(value * 1e6) / 1e6;
}

function nearlyEqual(left: number, right: number): boolean {
  return Math.abs(left - right) < 1e-6;
}
