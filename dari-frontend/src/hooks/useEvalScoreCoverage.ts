import { useEffect, useState } from "react";

import { getEval } from "@/lib/auth";
import type { EvalScoreCoverageByEval } from "@/lib/evalScoreCoverage";

/** Model and thinking-level score rows, keyed by selected eval id. */
export function useEvalScoreCoverage(
  organizationId: string,
  evalIds: string[],
  enabled: boolean,
): {
  scoreCoverage: EvalScoreCoverageByEval | null;
  error: string | null;
} {
  const evalIdsKey = [...evalIds].sort().join(",");
  const requestKey =
    enabled && evalIdsKey ? `${organizationId}:${evalIdsKey}` : null;
  const [result, setResult] = useState<{
    requestKey: string;
    scoreCoverage: EvalScoreCoverageByEval | null;
    error: string | null;
  }>({ requestKey: "", scoreCoverage: null, error: null });

  useEffect(() => {
    if (requestKey === null) return;

    let cancelled = false;
    const ids = evalIdsKey.split(",");
    Promise.all(ids.map((evalId) => getEval(organizationId, evalId)))
      .then((evals) => {
        if (cancelled) return;
        setResult({
          requestKey,
          scoreCoverage: Object.fromEntries(
            evals.map((item) => [
              item.id,
              item.scores.map((score) => ({
                modelId: score.model_id,
                thinkingLevel: score.thinking_level ?? null,
                score: score.score,
              })),
            ]),
          ),
          error: null,
        });
      })
      .catch((e) => {
        if (cancelled) return;
        setResult({
          requestKey,
          scoreCoverage: null,
          error: e instanceof Error ? e.message : String(e),
        });
      });
    return () => {
      cancelled = true;
    };
  }, [organizationId, evalIdsKey, requestKey]);

  if (requestKey === null) return { scoreCoverage: {}, error: null };
  if (result.requestKey !== requestKey) {
    return { scoreCoverage: null, error: null };
  }
  return { scoreCoverage: result.scoreCoverage, error: result.error };
}
