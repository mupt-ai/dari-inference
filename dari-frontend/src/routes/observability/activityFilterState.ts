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
import type {
  RoutingActivitySourceProtocol,
} from "@/lib/routingActivitySources";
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
import { resolveTimeRange } from "@/routes/observability/activityMetrics";
import {
  useActivityRefreshState,
  type TrackActivityRequest,
} from "@/routes/observability/activityRefreshState";
import type { DashboardFilters, TimeRange } from "@/routes/observability/types";
import {
  activitySourceProtocolsForView,
  type ActivityViewId,
} from "@/routes/observability/activityViews";

const ACTIVITY_REFRESH_INTERVAL_MS = 60_000;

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
  sourceProtocols: RoutingActivitySourceProtocol[];
};

export type { TrackActivityRequest } from "@/routes/observability/activityRefreshState";

export function useActivityFilters(
  organizationId: string,
  viewId: ActivityViewId,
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
  const sourceProtocols = useMemo<RoutingActivitySourceProtocol[]>(
    () => activitySourceProtocolsForView(viewId, filters.sourceProtocols),
    [filters.sourceProtocols, viewId],
  );
  const filterOptionsScopeKey = JSON.stringify([
    organizationId,
    sourceProtocols,
    filters.range,
    filters.rangeStart,
    filters.rangeEnd,
  ]);
  const filterOptionsResource =
    useScopedActivityResource<RoutingActivityFilterOptions>(
      filterOptionsScopeKey,
    );
  const refreshScopeKey = JSON.stringify([
    organizationId,
    sourceProtocols,
    viewScope,
  ]);
  const timeRange = useMemo(
    () => resolveTimeRange(filters, nowMs),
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
    if (filters.range === "custom") return;
    setNowMs(Date.now());
    const interval = window.setInterval(
      () => setNowMs(Date.now()),
      ACTIVITY_REFRESH_INTERVAL_MS,
    );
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
            start: new Date(timeRange.startMs),
            end: new Date(timeRange.endMs),
            sourceProtocols,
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
    sourceProtocols,
    timeRange.endMs,
    timeRange.startMs,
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
    sourceProtocols,
  };
}

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}
