import { useEffect, useMemo, useState } from "react";

import {
  listRouterModelCatalog,
  type RouterModel,
  type RouterModelGroup,
} from "@/lib/auth";

export function useRouterModelCatalog(organizationId: string): {
  groups: RouterModelGroup[] | null;
  models: RouterModel[];
  error: string | null;
} {
  const [groups, setGroups] = useState<RouterModelGroup[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setGroups(null);
    setError(null);
    listRouterModelCatalog(organizationId)
      .then((items) => {
        if (cancelled) return;
        setGroups(items);
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [organizationId]);

  const models = useMemo(
    () => groups?.flatMap((group) => group.models) ?? [],
    [groups]
  );

  return { groups, models, error };
}
