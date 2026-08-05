import { useEffect, useMemo, useRef, useState } from "react";
import { Activity, BookOpen, Wrench } from "lucide-react";

import {
  getRoutingToolSkillActivity,
  getRoutingToolSkillDetail,
  type RoutingToolSkillActivity,
  type RoutingToolSkillDetail,
  type RoutingToolSkillMode,
} from "@/lib/routingToolSkills";
import type { RoutingActivitySourceProtocol } from "@/lib/routingActivitySources";
import { errorMessage } from "@/lib/utils";
import {
  ActivityErrorBanner,
  EmptyState,
  MetricBand,
  Panel,
  SectionHeader,
} from "@/routes/observability/activityComponents";
import { formatPercent } from "@/routes/observability/activityMetrics";
import {
  routingQueryFilters,
  type TrackActivityRequest,
} from "@/routes/observability/activityFilterState";
import {
  activityFilterScopeKey,
  useScopedActivityResource,
} from "@/routes/observability/activityDataState";
import { ToolSkillDetailSheet } from "@/routes/observability/ToolSkillDetailSheet";
import {
  ToolSkillInventory,
  sortInventoryRows,
  type InventorySort,
  type InventorySortColumn,
} from "@/routes/observability/ToolSkillInventory";
import { ToolSkillTrendChart } from "@/routes/observability/ToolSkillTrendChart";
import { activityBucketSeconds } from "@/routes/observability/timeSeries";
import type {
  DashboardFilters,
  TimeRange,
} from "@/routes/observability/types";

const DEFAULT_SORT: InventorySort = { column: "uses", direction: "desc" };

const DEFAULT_SORT_DIRECTIONS: Record<
  InventorySortColumn,
  InventorySort["direction"]
> = {
  name: "asc",
  uses: "desc",
  latest: "desc",
};

export function ToolsView({
  organizationId,
  filters,
  timeRange,
  mode,
  sourceProtocols,
  refreshVersion,
  trackActivityRequest,
}: {
  organizationId: string;
  filters: DashboardFilters;
  timeRange: TimeRange;
  mode: RoutingToolSkillMode;
  sourceProtocols: RoutingActivitySourceProtocol[];
  refreshVersion: number;
  trackActivityRequest: TrackActivityRequest;
}) {
  const [searchQuery, setSearchQuery] = useState("");
  const [sort, setSort] = useState<InventorySort>(DEFAULT_SORT);
  const [seriesIds, setSeriesIds] = useState<string[] | null>(null);
  const filterScopeKey = activityFilterScopeKey(organizationId, filters);
  const activityScopeKey = JSON.stringify([
    filterScopeKey,
    mode,
    seriesIds,
  ]);
  const activityResource =
    useScopedActivityResource<RoutingToolSkillActivity>(activityScopeKey);
  const activity = activityResource.data;
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const detailScopeKey = JSON.stringify([
    filterScopeKey,
    mode,
    selectedId,
  ]);
  const detailResource =
    useScopedActivityResource<RoutingToolSkillDetail>(detailScopeKey);
  const detailTriggerRef = useRef<HTMLButtonElement | null>(null);

  const bucketSeconds = activityBucketSeconds(timeRange);

  useEffect(() => {
    const controller = new AbortController();
    const update = activityResource.begin();
    void trackActivityRequest(
      `${mode}-activity`,
      activityScopeKey,
      getRoutingToolSkillActivity(
        organizationId,
        {
          ...routingQueryFilters(filters, timeRange),
          mode,
          bucketSeconds,
          sourceProtocols,
          seriesIds: seriesIds ?? undefined,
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
    activityScopeKey,
    activityResource.begin,
    bucketSeconds,
    refreshVersion,
    sourceProtocols,
    timeRange.endMs,
    timeRange.startMs,
    trackActivityRequest,
  ]);

  useEffect(() => {
    if (!selectedId) return;
    const controller = new AbortController();
    const update = detailResource.begin();
    void trackActivityRequest(
      `${mode}-detail`,
      detailScopeKey,
      getRoutingToolSkillDetail(
        organizationId,
        {
          ...routingQueryFilters(filters, timeRange),
          mode,
          capabilityId: selectedId,
          bucketSeconds,
          sourceProtocols,
        },
        controller.signal,
      ),
      { optional: true },
    )
      .then(update.succeed)
      .catch((error: unknown) => {
        if (error instanceof DOMException && error.name === "AbortError") return;
        update.fail(errorMessage(error));
      });
    return () => controller.abort();
  }, [
    bucketSeconds,
    detailScopeKey,
    detailResource.begin,
    refreshVersion,
    sourceProtocols,
    timeRange.endMs,
    timeRange.startMs,
    trackActivityRequest,
  ]);

  const rows = useMemo(() => {
    const query = searchQuery.trim().toLocaleLowerCase();
    const matching = (activity?.items ?? []).filter((item) =>
      query
        ? `${item.observed_name} ${item.capability_id}`
            .toLocaleLowerCase()
            .includes(query)
        : true
    );
    return sortInventoryRows(matching, sort);
  }, [activity?.items, searchQuery, sort]);
  const selectedItem =
    activity?.items.find((item) => item.capability_id === selectedId) ?? null;
  const selectedSeriesIds = seriesIds ?? activity?.selected_series_ids ?? [];
  const isTools = mode === "tools";
  const itemNoun = isTools ? "Tools" : "Skills";
  const usageNoun = isTools ? "Tool Calls" : "Skill Uses";
  const topItem = activity?.items[0] ?? null;

  const closeDetail = () => setSelectedId(null);
  const resetScope = () => {
    setSeriesIds(null);
    closeDetail();
  };

  useEffect(() => {
    resetScope();
  }, [filterScopeKey]);
  const handleSort = (column: InventorySortColumn) => {
    setSort((current) =>
      current.column === column
        ? {
            column,
            direction: current.direction === "asc" ? "desc" : "asc",
          }
        : { column, direction: DEFAULT_SORT_DIRECTIONS[column] }
    );
  };

  return (
    <div className="space-y-6">
      {activityResource.error && !activity ? (
        <EmptyState
          title={`${isTools ? "Tool" : "Skill"} Activity Could Not Be Loaded`}
          description={activityResource.error}
        />
      ) : (
        <>
          {activityResource.error ? (
            <ActivityErrorBanner message={activityResource.error} />
          ) : null}
          <MetricBand
            className="xl:w-3/4"
            metrics={[
              {
                label: usageNoun,
                value: String(activity?.total_uses ?? 0),
                detail: isTools
                  ? "Model-Emitted Calls"
                  : "Explicit Skill Invocations",
                icon: isTools ? Wrench : BookOpen,
              },
              {
                label: `Active ${itemNoun}`,
                value: String(activity?.total_items ?? 0),
                detail: isTools
                  ? "Tools With At Least One Call"
                  : "Skills With At Least One Invocation",
                icon: Activity,
              },
              {
                label: `Top ${isTools ? "Tool" : "Skill"} Share`,
                value: formatPercent(
                  activity?.total_uses && topItem
                    ? topItem.uses / activity.total_uses
                    : 0
                ),
                detail: topItem?.observed_name ?? `No ${itemNoun}`,
                icon: isTools ? Wrench : BookOpen,
              },
            ]}
          />

          <Panel className="p-4">
            <SectionHeader
              title={`${usageNoun} Over Time`}
              description={
                isTools
                  ? "Named model-emitted calls"
                  : "Explicitly observed skill use"
              }
            />
            <div className="mt-4">
              <ToolSkillTrendChart
                mode={mode}
                points={activity?.series ?? []}
                items={activity?.items ?? []}
                selectedIds={selectedSeriesIds}
                timeRange={timeRange}
                loading={activityResource.isLoading && !activity}
                onSelectedIdsChange={setSeriesIds}
              />
            </div>
          </Panel>

          <ToolSkillInventory
            mode={mode}
            rows={rows}
            totalCount={activity?.items.length ?? 0}
            loading={activityResource.isLoading && !activity}
            sort={sort}
            searchQuery={searchQuery}
            onSearchQueryChange={(query) => {
              setSearchQuery(query);
              closeDetail();
            }}
            onSort={handleSort}
            onSelect={(row, trigger) => {
              detailTriggerRef.current = trigger;
              setSelectedId(row.capability_id);
            }}
          />
        </>
      )}

      <ToolSkillDetailSheet
        mode={mode}
        item={selectedItem}
        detail={detailResource.data}
        totalUses={activity?.total_uses ?? 0}
        timeRange={timeRange}
        loading={
          selectedId !== null &&
          detailResource.isLoading &&
          !detailResource.data
        }
        error={detailResource.error}
        open={selectedId !== null}
        onOpenChange={(open) => {
          if (!open) closeDetail();
        }}
        triggerRef={detailTriggerRef}
      />
    </div>
  );
}
