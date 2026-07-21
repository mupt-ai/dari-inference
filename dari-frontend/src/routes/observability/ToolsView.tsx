import { useEffect, useMemo, useRef, useState } from "react";
import { Activity, BookOpen, Wrench } from "lucide-react";

import {
  getRoutingToolSkillActivity,
  getRoutingToolSkillDetail,
  type RoutingToolSkillActivity,
  type RoutingToolSkillDetail,
  type RoutingToolSkillMode,
} from "@/lib/routingToolSkills";
import { errorMessage } from "@/lib/utils";
import {
  EmptyState,
  MetricBand,
  Panel,
  SectionHeader,
} from "@/routes/observability/activityComponents";
import { formatPercent } from "@/routes/observability/activityMetrics";
import { routingQueryFilters } from "@/routes/observability/activityFilterState";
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
}: {
  organizationId: string;
  filters: DashboardFilters;
  timeRange: TimeRange;
  mode: RoutingToolSkillMode;
}) {
  const [searchQuery, setSearchQuery] = useState("");
  const [sort, setSort] = useState<InventorySort>(DEFAULT_SORT);
  const [seriesIds, setSeriesIds] = useState<string[] | null>(null);
  const [activity, setActivity] = useState<RoutingToolSkillActivity | null>(null);
  const [activityError, setActivityError] = useState<string | null>(null);
  const [activityLoading, setActivityLoading] = useState(true);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<RoutingToolSkillDetail | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const detailTriggerRef = useRef<HTMLButtonElement | null>(null);

  const bucketSeconds = activityBucketSeconds(timeRange);

  useEffect(() => {
    const controller = new AbortController();
    setActivityLoading(true);
    setActivityError(null);
    void getRoutingToolSkillActivity(
      organizationId,
      {
        ...routingQueryFilters(filters, timeRange),
        mode,
        bucketSeconds,
        seriesIds: seriesIds ?? undefined,
      },
      controller.signal
    )
      .then(setActivity)
      .catch((error: unknown) => {
        if (error instanceof DOMException && error.name === "AbortError") return;
        setActivityError(errorMessage(error));
      })
      .finally(() => {
        if (!controller.signal.aborted) setActivityLoading(false);
      });
    return () => controller.abort();
  }, [
    bucketSeconds,
    filters.models,
    filters.peopleOrKeys,
    filters.provider,
    filters.routerId,
    filters.status,
    mode,
    organizationId,
    seriesIds,
    timeRange.endMs,
    timeRange.startMs,
  ]);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      setDetailError(null);
      setDetailLoading(false);
      return;
    }
    const controller = new AbortController();
    setDetail(null);
    setDetailError(null);
    setDetailLoading(true);
    void getRoutingToolSkillDetail(
      organizationId,
      {
        ...routingQueryFilters(filters, timeRange),
        mode,
        capabilityId: selectedId,
        bucketSeconds,
      },
      controller.signal
    )
      .then(setDetail)
      .catch((error: unknown) => {
        if (error instanceof DOMException && error.name === "AbortError") return;
        setDetailError(errorMessage(error));
      })
      .finally(() => {
        if (!controller.signal.aborted) setDetailLoading(false);
      });
    return () => controller.abort();
  }, [
    bucketSeconds,
    filters.models,
    filters.peopleOrKeys,
    filters.provider,
    filters.routerId,
    filters.status,
    mode,
    organizationId,
    selectedId,
    timeRange.endMs,
    timeRange.startMs,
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
    setActivity(null);
    closeDetail();
  };

  useEffect(() => {
    resetScope();
  }, [
    filters.models,
    filters.peopleOrKeys,
    filters.provider,
    filters.routerId,
    filters.status,
    timeRange.endMs,
    timeRange.startMs,
  ]);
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
      {activityError && !activity ? (
        <EmptyState
          title={`${isTools ? "Tool" : "Skill"} Activity Could Not Be Loaded`}
          description={activityError}
        />
      ) : (
        <>
          {activityError ? (
            <div className="border border-destructive/30 bg-destructive/5 px-3 py-2 text-xs text-destructive">
              {activityError}
            </div>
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
                loading={activityLoading && !activity}
                onSelectedIdsChange={setSeriesIds}
              />
            </div>
          </Panel>

          <ToolSkillInventory
            mode={mode}
            rows={rows}
            totalCount={activity?.items.length ?? 0}
            loading={activityLoading && !activity}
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
        detail={detail}
        totalUses={activity?.total_uses ?? 0}
        timeRange={timeRange}
        loading={detailLoading}
        error={detailError}
        open={selectedId !== null}
        onOpenChange={(open) => {
          if (!open) closeDetail();
        }}
        triggerRef={detailTriggerRef}
      />
    </div>
  );
}
