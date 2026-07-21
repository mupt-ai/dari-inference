import { useEffect, useState } from "react";

import { formatDateTime } from "@/lib/format";
import {
  getRoutingActivityOverview,
  type RoutingActivityOverview,
} from "@/lib/routingActivity";
import { errorMessage } from "@/lib/utils";
import { EmptyState } from "@/routes/observability/activityComponents";
import {
  routingQueryFilters,
} from "@/routes/observability/activityFilterState";
import { useActivityOutletContext } from "@/routes/observability/ActivityLayout";
import { OverviewView } from "@/routes/observability/OverviewView";
import { activityBucketSeconds } from "@/routes/observability/timeSeries";

export default function ActivityOverviewPage() {
  const {
    organizationId,
    filters,
    timeRange,
    setStatusText,
  } = useActivityOutletContext();
  const [overview, setOverview] = useState<RoutingActivityOverview | null>(null);
  const [overviewError, setOverviewError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setOverviewError(null);

    void getRoutingActivityOverview(
      organizationId,
      {
        ...routingQueryFilters(filters, timeRange),
        bucketSeconds: activityBucketSeconds(timeRange),
      },
      controller.signal,
    )
      .then((result) => {
        setOverview(result);
        setStatusText(
          `Updated ${formatDateTime(new Date().toISOString(), { seconds: true })}`,
        );
      })
      .catch((error: unknown) => {
        if (error instanceof DOMException && error.name === "AbortError") return;
        setOverviewError(errorMessage(error));
        setStatusText(undefined);
      });
    return () => controller.abort();
  }, [
    organizationId,
    filters.models,
    filters.peopleOrKeys,
    filters.provider,
    filters.routerId,
    filters.status,
    setStatusText,
    timeRange.endMs,
    timeRange.startMs,
  ]);

  if (overviewError) {
    return (
      <EmptyState
        title="Activity Could Not Be Loaded"
        description={overviewError}
      />
    );
  }
  return (
    <OverviewView
      overview={overview}
      timeRange={timeRange}
      filters={filters}
    />
  );
}
