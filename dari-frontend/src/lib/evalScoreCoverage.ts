import type { ReasoningEffort } from "./reasoning";
import { REASONING_EFFORTS } from "./reasoning";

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
  options?: { impute?: boolean },
): MissingEvalScoreCoverage[] {
  const impute = options?.impute ?? false;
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
          ? missingLevels.filter((level) =>
              canInterpolate(level, coveredLevels),
            )
          : [];
        const stillMissing = impute
          ? missingLevels.filter((level) => !canInterpolate(level, coveredLevels))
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

/**
 * Whether a missing thinking level can be linear-interpolated from two
 * bracketing known levels. Matches the router-core interpolation rule:
 * the level must have at least one known level strictly below and one
 * strictly above it in the REASONING_EFFORTS ordering.
 */
export function canInterpolate(
  level: ReasoningEffort,
  knownLevels: ReadonlySet<ReasoningEffort>,
): boolean {
  const idx = REASONING_EFFORTS.indexOf(level);
  const hasBelow = REASONING_EFFORTS.slice(0, idx).some((l) => knownLevels.has(l));
  const hasAbove = REASONING_EFFORTS.slice(idx + 1).some((l) => knownLevels.has(l));
  return hasBelow && hasAbove;
}
