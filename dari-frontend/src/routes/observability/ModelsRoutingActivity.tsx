import { useEffect, useState } from "react";

import {
  getRoutingActivityModels,
  type RoutingActivityModels,
} from "@/lib/routingActivity";
import { ModelsRoutingView } from "@/routes/observability/ModelsRoutingView";
import { EmptyState } from "@/routes/observability/activityComponents";
import { routingQueryFilters } from "@/routes/observability/activityFilterState";
import type {
  DashboardFilters,
  TimeRange,
} from "@/routes/observability/types";
import { errorMessage } from "@/lib/utils";

export function ModelsRoutingActivity({
  organizationId,
  filters,
  timeRange,
}: {
  organizationId: string;
  filters: DashboardFilters;
  timeRange: TimeRange;
}) {
  const [activity, setActivity] = useState<RoutingActivityModels | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setLoadError(null);
    void getRoutingActivityModels(
      organizationId,
      routingQueryFilters(filters, timeRange),
      controller.signal,
    )
      .then(setActivity)
      .catch((error: unknown) => {
        if (error instanceof DOMException && error.name === "AbortError")
          return;
        setLoadError(errorMessage(error));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [
    filters.models,
    filters.peopleOrKeys,
    filters.provider,
    filters.routerId,
    filters.status,
    organizationId,
    timeRange.endMs,
    timeRange.startMs,
  ]);

  return (
    <div aria-busy={loading}>
      {loadError ? (
        <EmptyState
          title="Models & Routing Could Not Be Loaded"
          description={loadError}
        />
      ) : (
        <ModelsRoutingView activity={activity} loading={loading} />
      )}
    </div>
  );
}
