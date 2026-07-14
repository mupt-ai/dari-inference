import type { ReasoningEffort } from "./reasoning";

export type EvalScoreCoverageRow = {
  modelId: string;
  thinkingLevel: ReasoningEffort | null;
};

export type EvalScoreCoverageByEval = Record<
  string,
  readonly EvalScoreCoverageRow[]
>;

export type MissingModelScoreCoverage = {
  modelId: string;
  modelHasScores: boolean;
  thinkingLevels: ReasoningEffort[];
};

export type MissingEvalScoreCoverage = {
  evalId: string;
  models: MissingModelScoreCoverage[];
};

export function missingEvalScoreCoverage(
  evalIds: readonly string[],
  scoreCoverage: EvalScoreCoverageByEval,
  modelThinkingLevels: Readonly<Record<string, readonly ReasoningEffort[]>>,
): MissingEvalScoreCoverage[] {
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

        return [
          {
            modelId,
            modelHasScores: modelRows.length > 0,
            thinkingLevels: missingLevels,
          },
        ];
      },
    );
    return missingModels.length > 0
      ? [{ evalId, models: missingModels }]
      : [];
  });
}
