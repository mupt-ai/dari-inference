import { useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";

import {
  getRoutingActivityFilterOptions,
  type RoutingActivityFilterOptions,
  type RoutingActivitySourceScope,
} from "@/lib/routingActivity";
import {
  activityFilterOptions,
  type ObservabilityFilterOptions,
} from "@/routes/observability/Filters";
import {
  activityFilterSearchFromParams,
  activityFiltersFromSearchParams,
  replaceActivityFilterParams,
} from "@/routes/observability/activityFilterParams";
import { resolveTimeRange } from "@/routes/observability/activityMetrics";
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
};

export function useActivityFilters(
  organizationId: string,
  sourceScope: RoutingActivitySourceScope,
): ActivityFilterState {
  const [searchParams, setSearchParams] = useSearchParams();
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [rawFilterOptions, setRawFilterOptions] =
    useState<RoutingActivityFilterOptions | null>(null);
  const filterSearch = activityFilterSearchFromParams(searchParams);
  const filters = useMemo(
    () => activityFiltersFromSearchParams(new URLSearchParams(filterSearch)),
    [filterSearch],
  );

  useEffect(() => {
    if (filters.range === "custom") return;
    setNowMs(Date.now());
    const interval = window.setInterval(() => setNowMs(Date.now()), 60_000);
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
  const timeRange = useMemo(
    () => resolveTimeRange(filters, nowMs),
    [filters.range, filters.rangeEnd, filters.rangeStart, nowMs],
  );

  useEffect(() => {
    const controller = new AbortController();
    setRawFilterOptions(null);
    void getRoutingActivityFilterOptions(
      organizationId,
      {
        start: new Date(timeRange.startMs),
        end: new Date(timeRange.endMs),
        sourceScope,
      },
      controller.signal,
    )
      .then(setRawFilterOptions)
      .catch((error: unknown) => {
        if (error instanceof DOMException && error.name === "AbortError") return;
        setRawFilterOptions(null);
      });
    return () => controller.abort();
  }, [organizationId, sourceScope, timeRange.endMs, timeRange.startMs]);

  const filterOptions = useMemo(
    () => activityFilterOptions(rawFilterOptions, filters),
    [filters, rawFilterOptions],
  );

  return {
    filters,
    setFilters,
    timeRange,
    filterOptions,
  };
}
