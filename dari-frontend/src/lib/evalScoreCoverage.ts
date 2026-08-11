import type { ReasoningEffort } from "./reasoning";

export type EvalScoreCoverageRow = {
  modelId: string;
  thinkingLevel: ReasoningEffort | null;
};

export type EvalScoreValueRow = EvalScoreCoverageRow & {
  score: number;
};

export type ResolvedEvalScore = {
  score: number;
  imputed: boolean;
};

export type EvalScoreCoverageByEval = Record<
  string,
  readonly EvalScoreValueRow[]
>;

export type EvalScoreRange = { minScore: number; maxScore: number };
export type ThinkingLevelRatios = ReadonlyMap<string, number>;

export type MissingModelScoreCoverage = {
  modelId: string;
  modelHasScores: boolean;
  thinkingLevels: ReasoningEffort[];
  imputableThinkingLevels: ReasoningEffort[];
  knownLevels: readonly ReasoningEffort[];
};

export type MissingEvalScoreCoverage = {
  evalId: string;
  models: MissingModelScoreCoverage[];
};

export function missingEvalScoreCoverage(
  evalIds: readonly string[],
  scoreCoverage: EvalScoreCoverageByEval,
  modelThinkingLevels: Readonly<Record<string, readonly ReasoningEffort[]>>,
  options?: {
    impute?: boolean;
    scoreRanges?: Readonly<Record<string, EvalScoreRange>>;
  },
): MissingEvalScoreCoverage[] {
  const impute = options?.impute ?? false;
  const ratios = createThinkingLevelRatios(
    scoreCoverage,
    options?.scoreRanges ?? inferredScoreRanges(scoreCoverage),
  );
  return evalIds.flatMap((evalId) => {
    const rows = scoreCoverage[evalId] ?? [];
    const missingModels = Object.entries(modelThinkingLevels).flatMap(
      ([modelId, enabledLevels]) => {
        const modelRows = rows.filter((row) => row.modelId === modelId);
        if (modelRows.some((row) => row.thinkingLevel === null)) return [];

        const coveredLevels = new Set(
          modelRows
            .map((row) => row.thinkingLevel)
            .filter((level): level is ReasoningEffort => level !== null),
        );
        const missingLevels = enabledLevels.filter(
          (level) => !coveredLevels.has(level),
        );
        if (missingLevels.length === 0) return [];

        const imputableLevels = impute
          ? missingLevels.filter(
              (level) =>
                pairwiseRatioScore(
                  rows,
                  modelId,
                  level,
                  options?.scoreRanges?.[evalId] ?? inferScoreRange(rows),
                  ratios,
                ) !== null,
            )
          : [];
        const imputableSet = new Set(imputableLevels);
        const stillMissing = impute
          ? missingLevels.filter((level) => !imputableSet.has(level))
          : missingLevels;

        if (stillMissing.length === 0 && imputableLevels.length === 0) return [];
        return [
          {
            modelId,
            modelHasScores: modelRows.length > 0,
            thinkingLevels: stillMissing,
            imputableThinkingLevels: imputableLevels,
            knownLevels: [...coveredLevels],
          },
        ];
      },
    );
    return missingModels.length > 0
      ? [{ evalId, models: missingModels }]
      : [];
  });
}

/** Resolves measured scores before applying router-core's pairwise ratios. */
export function resolveEvalScore(
  rows: readonly EvalScoreValueRow[],
  modelId: string,
  level: ReasoningEffort,
  options?: {
    impute?: boolean;
    minScore?: number;
    maxScore?: number;
    ratios?: ThinkingLevelRatios;
  },
): ResolvedEvalScore | null {
  const modelRows = rows.filter((row) => row.modelId === modelId);
  const exact = modelRows.find((row) => row.thinkingLevel === level);
  const generic = modelRows.find((row) => row.thinkingLevel === null);
  const match = exact ?? generic;
  if (match) return { score: match.score, imputed: false };
  if (!(options?.impute ?? false)) return null;

  const range = {
    minScore: options?.minScore ?? inferScoreRange(rows).minScore,
    maxScore: options?.maxScore ?? inferScoreRange(rows).maxScore,
  };
  const ratios =
    options?.ratios ?? createThinkingLevelRatios({ current: rows }, { current: range });
  const score = pairwiseRatioScore(rows, modelId, level, range, ratios);
  return score === null ? null : { score, imputed: true };
}

export function createThinkingLevelRatios(
  scoreCoverage: EvalScoreCoverageByEval,
  scoreRanges: Readonly<Record<string, EvalScoreRange>>,
): ThinkingLevelRatios {
  const samples = new Map<string, number[]>();
  for (const [evalId, rows] of Object.entries(scoreCoverage)) {
    const range = scoreRanges[evalId];
    if (range === undefined) continue;
    const width = range.maxScore - range.minScore;
    if (!Number.isFinite(width) || width <= 0) continue;
    const byModel = explicitScoresByModel(rows);
    for (const levels of byModel.values()) {
      for (const [targetLevel, targetScore] of levels) {
        for (const [anchorLevel, anchorScore] of levels) {
          if (targetLevel === anchorLevel) continue;
          const normalizedAnchor = (anchorScore - range.minScore) / width;
          const normalizedTarget = (targetScore - range.minScore) / width;
          if (normalizedAnchor <= 0) continue;
          const ratio = normalizedTarget / normalizedAnchor;
          if (!Number.isFinite(ratio) || ratio < 0) continue;
          const key = thinkingLevelPairKey(targetLevel, anchorLevel);
          const values = samples.get(key) ?? [];
          values.push(ratio);
          samples.set(key, values);
        }
      }
    }
  }
  return new Map([...samples].map(([key, values]) => [key, mean(values)]));
}

function pairwiseRatioScore(
  rows: readonly EvalScoreValueRow[],
  modelId: string,
  targetLevel: ReasoningEffort,
  range: EvalScoreRange,
  ratios: ThinkingLevelRatios,
): number | null {
  const width = range.maxScore - range.minScore;
  if (!Number.isFinite(width) || width <= 0) return null;
  const targetScores = explicitScoresByModel(rows).get(modelId);
  if (targetScores === undefined) return null;

  const estimates: number[] = [];
  for (const [anchorLevel, anchorScore] of targetScores) {
    const ratio = ratios.get(thinkingLevelPairKey(targetLevel, anchorLevel));
    if (ratio === undefined) continue;
    const normalizedAnchor = (anchorScore - range.minScore) / width;
    // A floor score contains no multiplicative signal and is excluded during
    // ratio learning, so it must not contribute an estimate either.
    if (normalizedAnchor <= 0) continue;
    const estimate = normalizedAnchor * ratio;
    // Discard an impossible anchor estimate without poisoning valid anchors.
    if (Number.isFinite(estimate) && estimate >= 0 && estimate <= 1) {
      estimates.push(estimate);
    }
  }
  if (estimates.length === 0) return null;
  const normalized = mean(estimates);
  // Match router core: omit implausible ratio estimates rather than clamping
  // them to an endpoint and making a missing score look measured.
  if (normalized < 0 || normalized > 1) return null;
  return Math.round((range.minScore + normalized * width) * 100) / 100;
}

function explicitScoresByModel(
  rows: readonly EvalScoreValueRow[],
): Map<string, Map<ReasoningEffort, number>> {
  const result = new Map<string, Map<ReasoningEffort, number>>();
  for (const row of rows) {
    if (row.thinkingLevel === null || !Number.isFinite(row.score)) continue;
    const levels = result.get(row.modelId) ?? new Map();
    if (!levels.has(row.thinkingLevel)) levels.set(row.thinkingLevel, row.score);
    result.set(row.modelId, levels);
  }
  return result;
}

function thinkingLevelPairKey(
  target: ReasoningEffort,
  anchor: ReasoningEffort,
): string {
  return `${target}\u0000${anchor}`;
}

function inferredScoreRanges(
  coverage: EvalScoreCoverageByEval,
): Record<string, EvalScoreRange> {
  return Object.fromEntries(
    Object.entries(coverage).map(([evalId, rows]) => [evalId, inferScoreRange(rows)]),
  );
}

function inferScoreRange(rows: readonly EvalScoreValueRow[]): EvalScoreRange {
  const scores = rows.map((row) => row.score).filter(Number.isFinite);
  return {
    minScore: scores.length === 0 ? 0 : Math.min(0, ...scores),
    maxScore: scores.length === 0 ? 0 : Math.max(...scores),
  };
}

function mean(values: readonly number[]): number {
  return values.reduce((total, value) => total + value, 0) / values.length;
}
