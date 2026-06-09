export const DEFAULT_EVAL_MIN_SCORE = "0";
export const DEFAULT_EVAL_MAX_SCORE = "100";

export type EvalScoreRange = {
  min_score: number;
  max_score: number;
};

export function parseEvalScoreRange(
  minScore: string,
  maxScore: string
): EvalScoreRange | null {
  if (!minScore.trim() || !maxScore.trim()) return null;
  const min_score = Number(minScore);
  const max_score = Number(maxScore);
  if (!Number.isFinite(min_score) || !Number.isFinite(max_score)) return null;
  if (min_score >= max_score) return null;
  return { min_score, max_score };
}

export function formatScoreRange(minScore: number, maxScore: number): string {
  return `${formatNumber(minScore)}–${formatNumber(maxScore)}`;
}

export function formatScore(score: number): string {
  return formatNumber(score);
}

function formatNumber(value: number): string {
  return Number.isInteger(value) ? String(value) : value.toFixed(2);
}
