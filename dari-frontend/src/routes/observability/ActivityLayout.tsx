import { useEffect, useMemo, useState } from "react";
import { Outlet, useLocation, useOutletContext } from "react-router-dom";

import type { RoutingActivitySourceScope } from "@/lib/routingActivity";
import type { AppContext } from "@/routes/AppLayout";
import { ActivityHeader } from "@/routes/observability/ActivityHeader";
import {
  useActivityFilters,
  type ActivityFilterState,
} from "@/routes/observability/activityFilterState";

export type ActivityOutletContext = ActivityFilterState & {
  organizationId: string;
  setStatusText: (statusText: string | undefined) => void;
};

export function ActivityLayout({
  sourceScope,
}: {
  sourceScope: RoutingActivitySourceScope;
}) {
  const ctx = useOutletContext<AppContext>();
  const location = useLocation();
  const { filters, setFilters, timeRange, filterOptions } = useActivityFilters(
    ctx.currentOrg.id,
    sourceScope,
  );
  const [statusText, setStatusText] = useState<string>();

  useEffect(() => setStatusText(undefined), [location.pathname]);

  const outletContext = useMemo<ActivityOutletContext>(
    () => ({
      filters,
      setFilters,
      timeRange,
      filterOptions,
      organizationId: ctx.currentOrg.id,
      setStatusText,
    }),
    [
      ctx.currentOrg.id,
      filterOptions,
      filters,
      setFilters,
      timeRange,
    ],
  );

  return (
    <div className="min-w-0 px-4 pt-5 pb-10 sm:px-6 sm:pt-6 sm:pb-10">
      <div className="mx-auto w-full max-w-[1600px]">
        <ActivityHeader
          organizationName={ctx.currentOrg.name}
          statusText={statusText}
          filters={filters}
          filterOptions={filterOptions}
          onFiltersChange={setFilters}
        />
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
