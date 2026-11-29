import { useEffect } from "react";

import {
  getRoutingActivityModels,
  type RoutingActivityModels,
} from "@/lib/routingActivity";
import { ModelsRoutingView } from "@/routes/observability/ModelsRoutingView";
import {
  ActivityErrorBanner,
  EmptyState,
} from "@/routes/observability/activityComponents";
import {
  routingQueryFilters,
  type TrackActivityRequest,
} from "@/routes/observability/activityFilterState";
import {
  activityFilterScopeKey,
  useScopedActivityResource,
} from "@/routes/observability/activityDataState";
import type {
  DashboardFilters,
  TimeRange,
} from "@/routes/observability/types";
import { errorMessage } from "@/lib/utils";

export function ModelsRoutingActivity({
  organizationId,
  filters,
  timeRange,
  refreshVersion,
  trackActivityRequest,
}: {
  organizationId: string;
  filters: DashboardFilters;
  timeRange: TimeRange;
  refreshVersion: number;
  trackActivityRequest: TrackActivityRequest;
}) {
  const sourceProtocols = filters.sourceProtocols;
  const activityScopeKey = activityFilterScopeKey(organizationId, filters);
  const activity =
    useScopedActivityResource<RoutingActivityModels>(
      "models",
      activityScopeKey,
    );

  useEffect(() => {
    const controller = new AbortController();
    const update = activity.begin();
    void trackActivityRequest(
      "models-routing",
      activityScopeKey,
      getRoutingActivityModels(
        organizationId,
        {
          ...routingQueryFilters(filters, timeRange),
          sourceProtocols,
        },
        controller.signal,
      ),
    )
      .then(update.succeed)
      .catch((error: unknown) => {
        if (error instanceof DOMException && error.name === "AbortError")
          return;
        update.fail(errorMessage(error));
      });
    return () => controller.abort();
  }, [
    activityScopeKey,
    activity.begin,
    refreshVersion,
    sourceProtocols,
    timeRange.endMs,
    timeRange.startMs,
    trackActivityRequest,
  ]);

  return (
    <div aria-busy={activity.isLoading}>
      {activity.error && !activity.data ? (
        <EmptyState
          title="Models & Routing Could Not Be Loaded"
          description={activity.error}
        />
      ) : (
        <div className="space-y-4">
          {activity.error ? (
            <ActivityErrorBanner message={activity.error} />
          ) : null}
          <ModelsRoutingView
            activity={activity.data}
            loading={activity.isLoading && !activity.data}
          />
        </div>
      )}
    </div>
  );
}
