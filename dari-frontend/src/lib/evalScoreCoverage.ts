import {
  createThinkingLevelRatios,
  resolveRouterEvalScore,
  type EvalForImputation,
  type EvalScoreForImputation,
  type ThinkingLevelRatios,
} from "@mupt-ai/dari-router/eval-score-imputation";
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
export type { ThinkingLevelRatios };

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

export function imputationCalibrationEvalIds(
  evals: readonly { id: string; organization_id: string | null }[],
  selectedEvalIds: ReadonlySet<string>,
): string[] {
  return evals
    .filter(
      (evalCard) =>
        evalCard.organization_id === null || selectedEvalIds.has(evalCard.id),
    )
    .map((evalCard) => evalCard.id);
}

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
  const ranges = options?.scoreRanges ?? inferredScoreRanges(scoreCoverage);
  const ratios = createThinkingLevelRatios(
    toRouterImputationEvals(scoreCoverage, ranges),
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
                resolveEvalScore(rows, modelId, level, {
                  impute: true,
                  minScore: ranges[evalId]?.minScore,
                  maxScore: ranges[evalId]?.maxScore,
                  ratios,
                }) !== null,
            )
          : [];
        const imputableSet = new Set(imputableLevels);
        const stillMissing = impute
          ? missingLevels.filter((level) => !imputableSet.has(level))
          : missingLevels;

        if (stillMissing.length === 0 && imputableLevels.length === 0) return [];
        return [{
          modelId,
          modelHasScores: modelRows.length > 0,
          thinkingLevels: stillMissing,
          imputableThinkingLevels: imputableLevels,
          knownLevels: [...coveredLevels],
        }];
      },
    );
    return missingModels.length > 0 ? [{ evalId, models: missingModels }] : [];
  });
}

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
  const range = {
    minScore: options?.minScore ?? inferScoreRange(rows).minScore,
    maxScore: options?.maxScore ?? inferScoreRange(rows).maxScore,
  };
  return resolveRouterEvalScore({
    scores: toRouterScores(rows),
    modelId,
    thinkingLevel: level,
    minScore: range.minScore,
    maxScore: range.maxScore,
    impute: options?.impute,
    ratios:
      options?.ratios ??
      createThinkingLevelRatios(
        toRouterImputationEvals({ current: rows }, { current: range }),
      ),
  });
}

export function toRouterImputationEvals(
  scoreCoverage: EvalScoreCoverageByEval,
  scoreRanges: Readonly<Record<string, EvalScoreRange>>,
): EvalForImputation[] {
  return Object.entries(scoreCoverage).flatMap(([evalId, rows]) => {
    const range = scoreRanges[evalId];
    if (range === undefined) return [];
    return [{
      min_score: range.minScore,
      max_score: range.maxScore,
      scores: toRouterScores(rows),
    } satisfies EvalForImputation];
  });
}

function toRouterScores(
  rows: readonly EvalScoreValueRow[],
): EvalScoreForImputation[] {
  return rows.map((row) => ({
    model_id: row.modelId,
    thinking_level: row.thinkingLevel,
    score: row.score,
  }));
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
