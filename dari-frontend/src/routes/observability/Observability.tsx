import { useEffect, useMemo, useState } from "react";
import { Navigate, useOutletContext } from "react-router-dom";

import { EmptyState } from "@/routes/observability/activityComponents";
import {
  getRoutingActivityOverview,
  type RoutingActivityOverview,
  type RoutingActivityStatus,
} from "@/lib/routingActivity";
import { formatDateTime } from "@/lib/format";
import {
  DEFAULT_FILTERS,
  Filters,
  type ObservabilityFilterOptions,
} from "@/routes/observability/Filters";
import { OverviewView } from "@/routes/observability/OverviewView";
import { resolveTimeRange } from "@/routes/observability/activityMetrics";
import type { DashboardFilters } from "@/routes/observability/types";
import type { AppContext } from "@/routes/AppLayout";
import { activityBucketSeconds } from "@/routes/observability/timeSeries";
import { canViewOrganizationActivity } from "@/lib/organizationRoles";
import { errorMessage } from "@/lib/utils";

export default function Observability() {
  const ctx = useOutletContext<AppContext>();
  if (!canViewOrganizationActivity(ctx.currentOrg.role)) {
    return <Navigate to="/routers" replace />;
  }
  return <ActivityOverview ctx={ctx} />;
}

function ActivityOverview({ ctx }: { ctx: AppContext }) {
  const [filters, setFilters] = useState<DashboardFilters>(DEFAULT_FILTERS);
  const [overview, setOverview] = useState<RoutingActivityOverview | null>(null);
  const [overviewError, setOverviewError] = useState<string | null>(null);
  const [overviewUpdatedAt, setOverviewUpdatedAt] = useState<string | null>(null);
  const [nowMs, setNowMs] = useState(() => Date.now());

  useEffect(() => {
    if (filters.range === "custom") return;
    setNowMs(Date.now());
    const interval = window.setInterval(() => setNowMs(Date.now()), 60_000);
    return () => window.clearInterval(interval);
  }, [filters.range]);

  const timeRange = useMemo(
    () => resolveTimeRange(filters, nowMs),
    [filters.range, filters.rangeEnd, filters.rangeStart, nowMs]
  );

  useEffect(() => {
    const controller = new AbortController();
    setOverviewError(null);

    const userIds = filters.peopleOrKeys
      .filter((identity) => identity.startsWith("person:"))
      .map((identity) => identity.slice("person:".length));
    const apiKeyIds = filters.peopleOrKeys
      .filter((identity) => identity.startsWith("key:"))
      .map((identity) => identity.slice("key:".length));
    void getRoutingActivityOverview(
      ctx.currentOrg.id,
      {
        start: new Date(timeRange.startMs),
        end: new Date(timeRange.endMs),
        bucketSeconds: activityBucketSeconds(timeRange),
        routerId: filters.routerId === "all" ? undefined : filters.routerId,
        apiKeyIds,
        userIds,
        models: filters.models,
        provider: filters.provider === "all" ? undefined : filters.provider,
        status:
          filters.status === "all"
            ? undefined
            : (filters.status as RoutingActivityStatus),
      },
      controller.signal
    )
      .then((result) => {
        setOverview(result);
        setOverviewUpdatedAt(new Date().toISOString());
      })
      .catch((error: unknown) => {
        if (error instanceof DOMException && error.name === "AbortError") return;
        setOverviewError(errorMessage(error));
      });
    return () => controller.abort();
  }, [
    ctx.currentOrg.id,
    filters.models,
    filters.peopleOrKeys,
    filters.provider,
    filters.routerId,
    filters.status,
    timeRange.endMs,
    timeRange.startMs,
  ]);

  const overviewFilterOptions = useMemo(
    () => activityFilterOptions(overview),
    [overview]
  );

  return (
    <div className="min-w-0 px-4 py-5 sm:px-6 sm:py-6">
      <div className="mx-auto w-full max-w-[1600px]">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-xl font-medium text-balance">Activity</h1>
              <span className="inline-flex h-6 items-center border border-border bg-muted/20 px-2 text-[10px] text-muted-foreground">
                OpenAI Chat Completions
              </span>
            </div>
            <p className="mt-1 max-w-3xl text-sm text-muted-foreground text-pretty">
              Routed model activity for {ctx.currentOrg.name}.
            </p>
          </div>
          <div className="shrink-0 text-left text-[10px] leading-5 text-muted-foreground lg:text-right">
            {overviewUpdatedAt
              ? `Updated ${formatDateTime(overviewUpdatedAt, { seconds: true })}`
              : "Loading Activity"}
          </div>
        </div>

        <div className="mt-6">
          <Filters
            value={filters}
            onChange={setFilters}
            options={overviewFilterOptions}
          />
        </div>

        <div className="mt-6">
          {overviewError ? (
            <EmptyState
              title="Activity Could Not Be Loaded"
              description={overviewError}
            />
          ) : (
            <OverviewView overview={overview} timeRange={timeRange} />
          )}
        </div>
      </div>
    </div>
  );
}

function activityFilterOptions(
  overview: RoutingActivityOverview | null
): ObservabilityFilterOptions {
  const options = overview?.filter_options;
  if (!options) {
    return { routers: [], identities: [], models: [], providers: [] };
  }
  return {
    routers: options.routers.map((router) => ({
      value: router.id,
      label: router.name,
    })),
    identities: [
      ...options.users.map((user) => ({
        value: `person:${user.id}`,
        label: user.name,
        detail: user.email,
      })),
      ...options.api_keys.map((apiKey) => ({
        value: `key:${apiKey.id}`,
        label: apiKey.label,
        detail: `${apiKey.assigned_user_name ?? "Shared / Unassigned"} · ${apiKey.key_prefix}…`,
      })),
    ],
    models: options.models.map((model) => ({
      value: model.id,
      label: model.id,
      detail: model.providers.join(", "),
    })),
    providers: options.providers.map((provider) => ({
      value: provider,
      label: provider,
    })),
  };
}
