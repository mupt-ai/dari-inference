import type { EvalSummary } from "./auth";

export function sortedPublicEvals(evals: EvalSummary[]): EvalSummary[] {
  return [...evals].sort(comparePublicEvals);
}

function comparePublicEvals(left: EvalSummary, right: EvalSummary): number {
  const scoreCountDifference = right.row_count - left.row_count;
  if (scoreCountDifference !== 0) return scoreCountDifference;

  const nameDifference = left.name.localeCompare(right.name);
  if (nameDifference !== 0) return nameDifference;

  return left.id.localeCompare(right.id);
}
