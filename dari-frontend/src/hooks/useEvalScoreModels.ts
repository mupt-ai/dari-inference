import { useEffect, useState } from "react";

import { getEval } from "@/lib/auth";

/** Model ids with a score row, per selected eval id. */
export function useEvalScoreModels(
  organizationId: string,
  evalIds: string[],
  enabled: boolean
): {
  scoreModels: Record<string, string[]> | null;
  error: string | null;
} {
  const [scoreModels, setScoreModels] = useState<Record<string, string[]> | null>(
    null
  );
  const [error, setError] = useState<string | null>(null);
  const evalIdsKey = [...evalIds].sort().join(",");

  useEffect(() => {
    if (!enabled || evalIdsKey === "") {
      setScoreModels({});
      setError(null);
      return;
    }
    let cancelled = false;
    setScoreModels(null);
    setError(null);
    const ids = evalIdsKey.split(",");
    Promise.all(ids.map((evalId) => getEval(organizationId, evalId)))
      .then((evals) => {
        if (cancelled) return;
        setScoreModels(
          Object.fromEntries(
            evals.map((item) => [
              item.id,
              [...new Set(item.scores.map((score) => score.model_id))],
            ])
          )
        );
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [organizationId, evalIdsKey, enabled]);

  return { scoreModels, error };
}
