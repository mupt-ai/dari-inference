import { useEffect, useState } from "react";

import { getEvalScorePreviewInputs } from "@/lib/auth";
import type {
  EvalScoreCoverageByEval,
  EvalScoreRange,
} from "@/lib/evalScoreCoverage";

export type EvalImputationReference = {
  id: string;
  range: EvalScoreRange;
  scores: EvalScoreCoverageByEval[string];
};

/** Authoritative scorecards and hidden calibration inputs from the backend. */
export function useEvalScoreCoverage(
  organizationId: string,
  modelIds: string[],
  enabled: boolean,
): {
  scoreCoverage: EvalScoreCoverageByEval | null;
  imputationReferences: EvalImputationReference[] | null;
  error: string | null;
} {
  const modelIdsKey = JSON.stringify([...modelIds].sort());
  const requestKey = enabled ? `${organizationId}:${modelIdsKey}` : null;
  const [result, setResult] = useState<{
    requestKey: string;
    scoreCoverage: EvalScoreCoverageByEval | null;
    imputationReferences: EvalImputationReference[] | null;
    error: string | null;
  }>({
    requestKey: "",
    scoreCoverage: null,
    imputationReferences: null,
    error: null,
  });

  useEffect(() => {
    if (requestKey === null) return;

    let cancelled = false;
    getEvalScorePreviewInputs(
      organizationId,
      JSON.parse(modelIdsKey) as string[],
    )
      .then((inputs) => {
        if (cancelled) return;
        setResult({
          requestKey,
          scoreCoverage: Object.fromEntries(
            inputs.evals.map((item) => [item.id, scoreRows(item.scores)]),
          ),
          imputationReferences: inputs.imputation_reference_evals.map((item) => ({
            id: item.id,
            range: { minScore: item.min_score, maxScore: item.max_score },
            scores: scoreRows(item.scores),
          })),
          error: null,
        });
      })
      .catch((error) => {
        if (cancelled) return;
        setResult({
          requestKey,
          scoreCoverage: null,
          imputationReferences: null,
          error: error instanceof Error ? error.message : String(error),
        });
      });
    return () => {
      cancelled = true;
    };
  }, [organizationId, modelIdsKey, requestKey]);

  if (requestKey === null) {
    return { scoreCoverage: {}, imputationReferences: [], error: null };
  }
  if (result.requestKey !== requestKey) {
    return { scoreCoverage: null, imputationReferences: null, error: null };
  }
  return {
    scoreCoverage: result.scoreCoverage,
    imputationReferences: result.imputationReferences,
    error: result.error,
  };
}

function scoreRows(
  scores: Array<{
    model_id: string;
    thinking_level?: EvalScoreCoverageByEval[string][number]["thinkingLevel"];
    score: number;
  }>,
): EvalScoreCoverageByEval[string] {
  return scores.map((score) => ({
    modelId: score.model_id,
    thinkingLevel: score.thinking_level ?? null,
    score: score.score,
  }));
}
