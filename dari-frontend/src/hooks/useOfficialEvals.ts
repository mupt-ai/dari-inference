import { useEffect, useState } from "react";

import { listOfficialEvals, type OfficialEvalCatalog } from "@/lib/auth";

export function useOfficialEvals(organizationId: string): {
  catalog: OfficialEvalCatalog | null;
  error: string | null;
} {
  const [catalog, setCatalog] = useState<OfficialEvalCatalog | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setCatalog(null);
    setError(null);
    listOfficialEvals(organizationId)
      .then((result) => {
        if (active) setCatalog(result);
      })
      .catch((cause: unknown) => {
        if (active) {
          setError(
            cause instanceof Error
              ? cause.message
              : "Unable to load Public Evals.",
          );
        }
      });
    return () => {
      active = false;
    };
  }, [organizationId]);

  return { catalog, error };
}
