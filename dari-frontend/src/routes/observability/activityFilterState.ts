import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useState,
} from "react";
import { useSearchParams } from "react-router-dom";

import {
  getRoutingActivityFilterOptions,
  type RoutingActivityFilterOptions,
} from "@/lib/routingActivity";
import {
  activityFilterOptions,
  type ObservabilityFilterOptions,
} from "@/routes/observability/Filters";
import {
  activityFilterSearchFromParams,
  activityFilterSearchParams,
  activityFiltersFromSearchParams,
  hasOrganizationActivitySearchParams,
  removeOrganizationActivitySearchParams,
  replaceActivityFilterParams,
  withoutOrganizationActivityFilters,
} from "@/routes/observability/activityFilterParams";
import { useScopedActivityResource } from "@/routes/observability/activityDataState";
import {
  activityFilterOptionsNowMs,
  activityRefreshIntervalMs,
  resolveTimeRange,
} from "@/routes/observability/activityMetrics";
import {
  useActivityRefreshState,
  type TrackActivityRequest,
} from "@/routes/observability/activityRefreshState";
import type { DashboardFilters, TimeRange } from "@/routes/observability/types";

export {
  activityFilterSearchFromParams,
  activityFilterSearchParams,
  activityFiltersFromSearchParams,
  routingQueryFilters,
} from "@/routes/observability/activityFilterParams";

export type ActivityFilterState = {
  filters: DashboardFilters;
  setFilters: (filters: DashboardFilters) => void;
  timeRange: TimeRange;
  filterOptions: ObservabilityFilterOptions;
  filterOptionsError: string | null;
  refreshVersion: number;
  refresh: () => void;
  isRefreshing: boolean;
  lastUpdatedAt: number | null;
  trackActivityRequest: TrackActivityRequest;
};

export type { TrackActivityRequest } from "@/routes/observability/activityRefreshState";

export function useActivityFilters(
  organizationId: string,
  viewScope: string,
): ActivityFilterState {
  const [searchParams, setSearchParams] = useSearchParams();
  const [filterOrganization, setFilterOrganization] = useState({
    id: organizationId,
    resetPending: false,
  });
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [refreshVersion, setRefreshVersion] = useState(0);
  const filterSearch = activityFilterSearchFromParams(searchParams);
  const parsedFilters = useMemo(
    () => activityFiltersFromSearchParams(new URLSearchParams(filterSearch)),
    [filterSearch],
  );
  const organizationChanged = filterOrganization.id !== organizationId;
  const organizationFilterResetPending =
    organizationChanged ||
    (filterOrganization.id === organizationId &&
      filterOrganization.resetPending);
  const filters = useMemo(
    () =>
      organizationFilterResetPending
        ? withoutOrganizationActivityFilters(parsedFilters)
        : parsedFilters,
    [organizationFilterResetPending, parsedFilters],
  );
  const filterOptionsScopeKey = JSON.stringify([
    organizationId,
    filters.sourceProtocols,
    filters.range,
    filters.rangeStart,
    filters.rangeEnd,
  ]);
  const filterOptionsResource =
    useScopedActivityResource<RoutingActivityFilterOptions>(
      "filter-options",
      filterOptionsScopeKey,
    );
  const refreshScopeKey = JSON.stringify([
    organizationId,
    filters.sourceProtocols,
    viewScope,
  ]);
  const timeRange = useMemo(
    () => resolveTimeRange(filters, nowMs),
    [filters.range, filters.rangeEnd, filters.rangeStart, nowMs],
  );
  const filterOptionsTimeRange = useMemo(
    () => resolveTimeRange(filters, activityFilterOptionsNowMs(nowMs)),
    [filters.range, filters.rangeEnd, filters.rangeStart, nowMs],
  );
  const requestGenerationKey = JSON.stringify([
    refreshScopeKey,
    activityFilterSearchParams(filters).toString(),
    timeRange.startMs,
    timeRange.endMs,
    refreshVersion,
  ]);
  const refreshState = useActivityRefreshState(
    requestGenerationKey,
    refreshScopeKey,
  );

  useLayoutEffect(() => {
    const hasOrganizationFilters =
      hasOrganizationActivitySearchParams(searchParams);
    if (organizationChanged) {
      setFilterOrganization({
        id: organizationId,
        resetPending: hasOrganizationFilters,
      });
    } else if (!filterOrganization.resetPending) {
      return;
    }
    if (!hasOrganizationFilters) {
      if (!filterOrganization.resetPending) return;
      setFilterOrganization({ id: organizationId, resetPending: false });
      return;
    }
    setSearchParams(
      (current) => {
        const next = new URLSearchParams(current);
        removeOrganizationActivitySearchParams(next);
        return next;
      },
      { replace: true },
    );
  }, [
    filterOrganization.resetPending,
    organizationChanged,
    organizationId,
    searchParams,
    setSearchParams,
  ]);

  useEffect(() => {
    setNowMs(Date.now());
    const intervalMs = activityRefreshIntervalMs(filters.range);
    if (intervalMs === null) return;
    const interval = window.setInterval(() => setNowMs(Date.now()), intervalMs);
    return () => window.clearInterval(interval);
  }, [filters.range]);

  const setFilters = useCallback(
    (nextFilters: DashboardFilters) => {
      setSearchParams(
        (current) => {
          const next = new URLSearchParams(current);
          replaceActivityFilterParams(next, nextFilters);
          next.delete("page");
          next.delete("focus_key");
          next.delete("focus_person");
          next.delete("focus_skill");
          return next;
        },
        { replace: true },
      );
    },
    [setSearchParams],
  );
  const refresh = useCallback(() => {
    setNowMs(Date.now());
    setRefreshVersion((current) => current + 1);
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    const update = filterOptionsResource.begin();
    void refreshState
      .trackActivityRequest(
        "filter-options",
        filterOptionsScopeKey,
        getRoutingActivityFilterOptions(
          organizationId,
          {
            start: new Date(filterOptionsTimeRange.startMs),
            end: new Date(filterOptionsTimeRange.endMs),
            sourceProtocols: filters.sourceProtocols,
          },
          controller.signal,
        ),
      )
      .then(update.succeed)
      .catch((error: unknown) => {
        if (isAbortError(error)) return;
        update.fail("Filter options could not be loaded. Refresh to retry.");
        console.error("Activity filter options could not be refreshed.", error);
      });
    return () => controller.abort();
  }, [
    filterOptionsScopeKey,
    organizationId,
    filterOptionsResource.begin,
    refreshVersion,
    refreshState.trackActivityRequest,
    filters.sourceProtocols,
    filterOptionsTimeRange.endMs,
    filterOptionsTimeRange.startMs,
  ]);

  const filterOptions = useMemo(
    () => activityFilterOptions(filterOptionsResource.data, filters),
    [filterOptionsResource.data, filters],
  );

  return {
    filters,
    setFilters,
    timeRange,
    filterOptions,
    filterOptionsError: filterOptionsResource.error,
    refreshVersion,
    refresh,
    isRefreshing: refreshState.isRefreshing,
    lastUpdatedAt: refreshState.lastUpdatedAt,
    trackActivityRequest: refreshState.trackActivityRequest,
  };
}

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}
