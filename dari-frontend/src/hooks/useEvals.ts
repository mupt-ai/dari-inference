import { useEffect, useState } from "react";

import { listEvals, type EvalSummary } from "@/lib/auth";

export function useEvals(organizationId: string): {
  evals: EvalSummary[] | null;
  error: string | null;
} {
  const [evals, setEvals] = useState<EvalSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setEvals(null);
    setError(null);
    listEvals(organizationId)
      .then((items) => {
        if (!cancelled) setEvals(items);
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [organizationId]);

  return { evals, error };
}
