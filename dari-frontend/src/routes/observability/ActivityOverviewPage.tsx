import { useEffect } from "react";

import {
  getRoutingActivityOverview,
  type RoutingActivityOverview,
} from "@/lib/routingActivity";
import { errorMessage } from "@/lib/utils";
import {
  ActivityErrorBanner,
  EmptyState,
} from "@/routes/observability/activityComponents";
import { routingQueryFilters } from "@/routes/observability/activityFilterState";
import {
  activityFilterScopeKey,
  useScopedActivityResource,
} from "@/routes/observability/activityDataState";
import { useActivityOutletContext } from "@/routes/observability/ActivityLayout";
import { OverviewView } from "@/routes/observability/OverviewView";
import { activityBucketSeconds } from "@/routes/observability/timeSeries";

export default function ActivityOverviewPage() {
  const {
    organizationId,
    filters,
    timeRange,
    refreshVersion,
    trackActivityRequest,
  } = useActivityOutletContext();
  const overviewScopeKey = activityFilterScopeKey(organizationId, filters);
  const overview = useScopedActivityResource<RoutingActivityOverview>(
    "overview",
    overviewScopeKey,
  );

  useEffect(() => {
    const controller = new AbortController();
    const update = overview.begin();

    void trackActivityRequest(
      "overview",
      overviewScopeKey,
      getRoutingActivityOverview(
        organizationId,
        {
          ...routingQueryFilters(filters, timeRange),
          bucketSeconds: activityBucketSeconds(timeRange),
          sourceProtocols: filters.sourceProtocols,
        },
        controller.signal,
      ),
    )
      .then(update.succeed)
      .catch((error: unknown) => {
        if (error instanceof DOMException && error.name === "AbortError") return;
        update.fail(errorMessage(error));
      });
    return () => controller.abort();
  }, [
    overviewScopeKey,
    overview.begin,
    organizationId,
    refreshVersion,
    filters.sourceProtocols,
    timeRange.endMs,
    timeRange.startMs,
    trackActivityRequest,
  ]);

  if (overview.error && !overview.data) {
    return (
      <EmptyState
        title="Activity Could Not Be Loaded"
        description={overview.error}
      />
    );
  }
  return (
    <div className="space-y-4">
      {overview.error ? <ActivityErrorBanner message={overview.error} /> : null}
      <OverviewView
        overview={overview.data}
        timeRange={timeRange}
        filters={filters}
      />
    </div>
  );
}
