import { useEffect, useState } from "react";

import {
  listRouterModelSuggestions,
  type RouterModelSuggestion,
} from "@/lib/auth";

export function useRouterModelSuggestions(organizationId: string): {
  suggestions: RouterModelSuggestion[] | null;
  error: string | null;
} {
  const [suggestions, setSuggestions] = useState<RouterModelSuggestion[] | null>(
    null,
  );
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setSuggestions(null);
    setError(null);
    listRouterModelSuggestions(organizationId)
      .then((items) => {
        if (cancelled) return;
        setSuggestions(items);
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [organizationId]);

  return { suggestions, error };
}
