import { useCallback, useLayoutEffect, useRef, useState } from "react";

import { activityFilterSearchParams } from "@/routes/observability/activityFilterParams";
import type { DashboardFilters } from "@/routes/observability/types";

type StoredActivityResource<T> = {
  scopeKey: string;
  data: T | null;
  error: string | null;
  isLoading: boolean;
};

export type ActivityResource<T> = {
  data: T | null;
  error: string | null;
  isLoading: boolean;
  begin: () => ActivityResourceUpdate<T>;
};

export type ActivityResourceUpdate<T> = {
  succeed: (data: T) => void;
  fail: (error: string) => void;
};

export function activityFilterScopeKey(
  organizationId: string,
  filters: DashboardFilters,
): string {
  return `${organizationId}?${activityFilterSearchParams(filters).toString()}`;
}

export function useScopedActivityResource<T>(
  scopeKey: string,
): ActivityResource<T> {
  const [stored, setStored] = useState<StoredActivityResource<T> | null>(null);
  const committedScopeKey = useRef(scopeKey);
  const activeRequest = useRef<{ scopeKey: string; token: symbol } | null>(
    null,
  );

  useLayoutEffect(() => {
    committedScopeKey.current = scopeKey;
    activeRequest.current = null;
  }, [scopeKey]);

  const begin = useCallback(() => {
    const token = Symbol(scopeKey);
    activeRequest.current = { scopeKey, token };
    setStored((current) => ({
      scopeKey,
      data: current?.scopeKey === scopeKey ? current.data : null,
      error: null,
      isLoading: true,
    }));

    const ownsCurrentRequest = () =>
      committedScopeKey.current === scopeKey &&
      activeRequest.current?.scopeKey === scopeKey &&
      activeRequest.current.token === token;

    return {
      succeed: (data: T) => {
        if (!ownsCurrentRequest()) return;
        activeRequest.current = null;
        setStored({ scopeKey, data, error: null, isLoading: false });
      },
      fail: (error: string) => {
        if (!ownsCurrentRequest()) return;
        activeRequest.current = null;
        setStored((current) => ({
          scopeKey,
          data: current?.scopeKey === scopeKey ? current.data : null,
          error,
          isLoading: false,
        }));
      },
    };
  }, [scopeKey]);

  const current =
    stored?.scopeKey === scopeKey
      ? stored
      : { data: null, error: null, isLoading: true };

  return {
    data: current.data,
    error: current.error,
    isLoading: current.isLoading,
    begin,
  };
}
