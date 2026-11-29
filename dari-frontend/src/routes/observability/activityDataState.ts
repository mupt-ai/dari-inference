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

// The last data each scope loaded, kept across unmounts: returning to an
// Activity tab shows what it last showed while it refreshes, instead of
// loading from nothing.
const MAX_REMEMBERED_SCOPES = 100;
const remembered = new Map<string, unknown>();

function remember(scopeKey: string, data: unknown): void {
  remembered.delete(scopeKey);
  remembered.set(scopeKey, data);
  if (remembered.size > MAX_REMEMBERED_SCOPES) {
    remembered.delete(remembered.keys().next().value!);
  }
}

function rememberedData<T>(scopeKey: string): T | null {
  return (remembered.get(scopeKey) as T | undefined) ?? null;
}

export function activityFilterScopeKey(
  organizationId: string,
  filters: DashboardFilters,
): string {
  return `${organizationId}?${activityFilterSearchParams(filters).toString()}`;
}

/**
 * One Activity read: `resource` names what is read and `scope` the filters it
 * is read under. Two reads under the same filters are different resources,
 * and never see each other's data.
 */
export function useScopedActivityResource<T>(
  resource: string,
  scope: string,
): ActivityResource<T> {
  const scopeKey = `${resource}\n${scope}`;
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
      data:
        current?.scopeKey === scopeKey
          ? current.data
          : rememberedData<T>(scopeKey),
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
        remember(scopeKey, data);
        setStored({ scopeKey, data, error: null, isLoading: false });
      },
      fail: (error: string) => {
        if (!ownsCurrentRequest()) return;
        activeRequest.current = null;
        setStored((current) => ({
          scopeKey,
          data:
            current?.scopeKey === scopeKey
              ? current.data
              : rememberedData<T>(scopeKey),
          error,
          isLoading: false,
        }));
      },
    };
  }, [scopeKey]);

  const current =
    stored?.scopeKey === scopeKey
      ? stored
      : { data: rememberedData<T>(scopeKey), error: null, isLoading: true };

  return {
    data: current.data,
    error: current.error,
    isLoading: current.isLoading,
    begin,
  };
}
