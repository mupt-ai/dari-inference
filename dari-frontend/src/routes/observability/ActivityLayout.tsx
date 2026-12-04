import { useMemo } from "react";
import { Outlet, useLocation, useOutletContext } from "react-router-dom";

import { canViewOrganizationActivity } from "@/lib/organizationRoles";
import type { AppContext } from "@/routes/AppLayout";
import { ActivityErrorBanner } from "@/routes/observability/activityComponents";
import { ActivityHeader } from "@/routes/observability/ActivityHeader";
import { activityViewsFor } from "@/routes/observability/activityViews";
import {
  useActivityFilters,
  type ActivityFilterState,
} from "@/routes/observability/activityFilterState";

export type ActivityOutletContext = ActivityFilterState & {
  organizationId: string;
};

export function ActivityLayout() {
  const ctx = useOutletContext<AppContext>();
  const location = useLocation();
  const activityFilters = useActivityFilters(
    ctx.currentOrg.id,
    location.pathname,
  );
  const { filters, setFilters, timeRange, filterOptions } = activityFilters;

  const outletContext = useMemo<ActivityOutletContext>(
    () => ({
      filters,
      setFilters,
      timeRange,
      filterOptions,
      filterOptionsError: activityFilters.filterOptionsError,
      refreshVersion: activityFilters.refreshVersion,
      refresh: activityFilters.refresh,
      isRefreshing: activityFilters.isRefreshing,
      lastUpdatedAt: activityFilters.lastUpdatedAt,
      trackActivityRequest: activityFilters.trackActivityRequest,
      organizationId: ctx.currentOrg.id,
    }),
    [
      ctx.currentOrg.id,
      filterOptions,
      filters,
      activityFilters.filterOptionsError,
      activityFilters.isRefreshing,
      activityFilters.lastUpdatedAt,
      activityFilters.refresh,
      activityFilters.refreshVersion,
      activityFilters.trackActivityRequest,
      setFilters,
      timeRange,
    ],
  );

  return (
    <div className="min-w-0 px-4 pt-5 pb-10 sm:px-6 sm:pt-6 sm:pb-10">
      <div className="mx-auto w-full max-w-[1600px]">
        <ActivityHeader
          lastUpdatedAt={activityFilters.lastUpdatedAt}
          filters={filters}
          filterOptions={filterOptions}
          onFiltersChange={setFilters}
          isRefreshing={activityFilters.isRefreshing}
          onRefresh={activityFilters.refresh}
          showSourceProtocols
          views={activityViewsFor(canViewOrganizationActivity(ctx.currentOrg.role))}
          // Pull requests are listed by when sessions were linked, not by these filters.
          showFilters={!location.pathname.startsWith("/activity/pull-requests")}
        />
        {activityFilters.filterOptionsError ? (
          <div className="mt-4">
            <ActivityErrorBanner
              message={activityFilters.filterOptionsError}
            />
          </div>
        ) : null}
        <div key={ctx.currentOrg.id} className="mt-6">
          <Outlet context={outletContext} />
        </div>
      </div>
    </div>
  );
}

export function useActivityOutletContext(): ActivityOutletContext {
  return useOutletContext<ActivityOutletContext>();
}
