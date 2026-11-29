import { useDeferredValue, useEffect, useRef, useState } from "react";
import { Activity, BookOpen, FileSearch, Wrench } from "lucide-react";
import { useSearchParams } from "react-router-dom";

import { Skeleton } from "@/components/ui/skeleton";
import {
  getRoutingToolSkillActivity,
  getRoutingToolSkillDetail,
  getRoutingToolSkillInventory,
  type RoutingToolSkillActivity,
  type RoutingToolSkillDetail,
  type RoutingToolSkillInventoryPage,
  type RoutingToolSkillMode,
} from "@/lib/routingToolSkills";
import { cn, errorMessage } from "@/lib/utils";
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
  type InventorySort,
  type InventorySortColumn,
} from "@/routes/observability/ToolSkillInventory";
import {
  SkillActivityComparisonChart,
  type SkillActivityViewMode,
} from "@/routes/observability/SkillActivityComparisonChart";
import { ToolSkillTrendChart } from "@/routes/observability/ToolSkillTrendChart";
import { activityBucketSeconds } from "@/routes/observability/timeSeries";
import { ALL_TOOL_SKILL_SERIES_ID } from "@/routes/observability/toolSkillTrendData";
import type {
  DashboardFilters,
  TimeRange,
} from "@/routes/observability/types";

const DEFAULT_SORT: InventorySort = { column: "uses", direction: "desc" };
const INVENTORY_PAGE_SIZE = 20;

const DEFAULT_SORT_DIRECTIONS: Record<
  InventorySortColumn,
  InventorySort["direction"]
> = {
  name: "asc",
  uses: "desc",
  file_reads: "desc",
  latest: "desc",
};

export function ToolsView({
  organizationId,
  filters,
  timeRange,
  mode,
  refreshVersion,
  trackActivityRequest,
}: {
  organizationId: string;
  filters: DashboardFilters;
  timeRange: TimeRange;
  mode: RoutingToolSkillMode;
  refreshVersion: number;
  trackActivityRequest: TrackActivityRequest;
}) {
  const [searchParams, setSearchParams] = useSearchParams();
  const sourceProtocols = filters.sourceProtocols;
  const [searchQuery, setSearchQuery] = useState("");
  const deferredSearchQuery = useDeferredValue(searchQuery.trim());
  const [sort, setSort] = useState<InventorySort>(DEFAULT_SORT);
  const [requestedPage, setRequestedPage] = useState(1);
  const [seriesIds, setSeriesIds] = useState<string[] | null>(null);
  const [skillActivityView, setSkillActivityView] =
    useState<SkillActivityViewMode>("aggregate");
  const isTools = mode === "tools";
  const focusedSkillId = isTools ? null : searchParams.get("focus_skill");
  const seriesMetric = isTools ? "uses" : "activity";
  const filteredSeriesIds =
    seriesIds?.filter((id) => id !== ALL_TOOL_SKILL_SERIES_ID) ?? null;
  const requestedSeriesIds = filteredSeriesIds?.length
    ? filteredSeriesIds
    : null;
  const filterScopeKey = activityFilterScopeKey(organizationId, filters);
  const activityScopeKey = JSON.stringify([
    filterScopeKey,
    mode,
    seriesMetric,
    requestedSeriesIds,
  ]);
  const activityResource =
    useScopedActivityResource<RoutingToolSkillActivity>(
      "tool-skill-activity",
      activityScopeKey,
    );
  const activity = activityResource.data;
  const inventoryScopeKey = JSON.stringify([
    filterScopeKey,
    mode,
    deferredSearchQuery,
    sort,
    requestedPage,
  ]);
  const inventoryResource =
    useScopedActivityResource<RoutingToolSkillInventoryPage>(
      "tool-skill-inventory",
      inventoryScopeKey,
    );
  const inventory = inventoryResource.data;
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const detailScopeKey = JSON.stringify([
    filterScopeKey,
    mode,
    selectedId,
  ]);
  const detailResource =
    useScopedActivityResource<RoutingToolSkillDetail>(
      "tool-skill-detail",
      detailScopeKey,
    );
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
          seriesMetric,
          seriesIds: requestedSeriesIds ?? undefined,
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
    seriesMetric,
    sourceProtocols,
    timeRange.endMs,
    timeRange.startMs,
    trackActivityRequest,
  ]);

  useEffect(() => {
    const controller = new AbortController();
    const update = inventoryResource.begin();
    void trackActivityRequest(
      `${mode}-inventory`,
      inventoryScopeKey,
      getRoutingToolSkillInventory(
        organizationId,
        {
          ...routingQueryFilters(filters, timeRange),
          mode,
          sourceProtocols,
          search: deferredSearchQuery,
          sortBy: sort.column,
          sortDirection: sort.direction,
          limit: INVENTORY_PAGE_SIZE,
          offset: (requestedPage - 1) * INVENTORY_PAGE_SIZE,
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
    deferredSearchQuery,
    inventoryResource.begin,
    inventoryScopeKey,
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

  const rows = inventory?.items ?? [];
  const pageCount = Math.max(
    1,
    Math.ceil((inventory?.total_items ?? 0) / INVENTORY_PAGE_SIZE),
  );
  const selectedItem =
    rows.find((item) => item.capability_id === selectedId) ??
    activity?.items.find((item) => item.capability_id === selectedId) ??
    (detailResource.data?.item.capability_id === selectedId
      ? detailResource.data.item
      : null) ??
    null;
  const selectedSeriesIds = seriesIds ?? [ALL_TOOL_SKILL_SERIES_ID];
  const topItem = activity?.items[0] ?? null;
  const activityLoading = activityResource.isLoading && !activity;

  const closeDetail = () => {
    setSelectedId(null);
    if (!focusedSkillId) return;
    setSearchParams(
      (current) => {
        const next = new URLSearchParams(current);
        next.delete("focus_skill");
        return next;
      },
      { replace: true },
    );
  };
  const resetScope = () => {
    setSeriesIds(null);
    setSelectedId(null);
  };

  useEffect(() => {
    resetScope();
    setRequestedPage(1);
  }, [filterScopeKey, mode]);
  useEffect(() => {
    if (!focusedSkillId) return;
    setSelectedId(focusedSkillId);
  }, [focusedSkillId]);
  useEffect(() => {
    if (!inventory || requestedPage <= pageCount) return;
    setRequestedPage(pageCount);
    closeDetail();
  }, [inventory, pageCount, requestedPage]);
  const handleSort = (column: InventorySortColumn) => {
    setSort((current) =>
      current.column === column
        ? {
            column,
            direction: current.direction === "asc" ? "desc" : "asc",
          }
        : { column, direction: DEFAULT_SORT_DIRECTIONS[column] }
    );
    setRequestedPage(1);
    closeDetail();
  };
  const summaryMetrics = isTools
    ? [
        {
          label: "Tool Calls",
          value: activityLoading ? (
            <Skeleton className="h-7 w-16" />
          ) : (
            String(activity?.total_uses ?? 0)
          ),
          detail: "Model-Emitted Calls",
          icon: Wrench,
        },
        {
          label: "Active Tools",
          value: activityLoading ? (
            <Skeleton className="h-7 w-16" />
          ) : (
            String(activity?.total_items ?? 0)
          ),
          detail: "Tools With At Least One Call",
          icon: Activity,
        },
        {
          label: "Top Tool Share",
          value: activityLoading ? (
            <Skeleton className="h-7 w-16" />
          ) : (
            formatPercent(
              activity?.total_uses && topItem
                ? topItem.uses / activity.total_uses
                : 0,
            )
          ),
          detail: activityLoading
            ? "Loading Activity"
            : topItem?.observed_name ?? "No Tools",
          icon: Wrench,
        },
      ]
    : [
        {
          label: "Skill Uses",
          value: activityLoading ? (
            <Skeleton className="h-7 w-16" />
          ) : (
            String(activity?.total_uses ?? 0)
          ),
          detail: "Confirmed Invocations",
          icon: BookOpen,
        },
        {
          label: "Skill File Reads",
          value: activityLoading ? (
            <Skeleton className="h-7 w-16" />
          ) : (
            String(activity?.total_file_reads ?? 0)
          ),
          detail: "Likely Skill Loads",
          icon: FileSearch,
        },
        {
          label: "Observed Skills",
          value: activityLoading ? (
            <Skeleton className="h-7 w-16" />
          ) : (
            String(activity?.total_items ?? 0)
          ),
          detail: "Skills With Uses or File Reads",
          icon: Activity,
        },
      ];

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
          <MetricBand className="xl:w-3/4" metrics={summaryMetrics} />

          <Panel className="p-4">
            <SectionHeader
              title={`${isTools ? "Tool Calls" : "Skill Activity"} Over Time`}
              description={
                isTools
                  ? "Named model-emitted calls"
                  : "Confirmed uses and catalog-matched file reads"
              }
              action={
                isTools ? null : (
                  <div
                    className="inline-flex overflow-hidden rounded-md border border-input bg-background"
                    role="group"
                    aria-label="Skill activity chart view"
                  >
                    {(
                      [
                        { value: "aggregate", label: "Aggregate" },
                        { value: "separate", label: "Separate" },
                      ] as const
                    ).map((option, index) => (
                      <button
                        key={option.value}
                        type="button"
                        onClick={() => setSkillActivityView(option.value)}
                        aria-pressed={skillActivityView === option.value}
                        className={cn(
                          "h-7 px-2.5 text-xs focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
                          index > 0 && "border-l border-border",
                          skillActivityView === option.value
                            ? "bg-foreground text-background"
                            : "text-muted-foreground hover:text-foreground",
                        )}
                      >
                        {option.label}
                      </button>
                    ))}
                  </div>
                )
              }
            />
            <div className="mt-4">
              {isTools ? (
                <ToolSkillTrendChart
                  key={`${filterScopeKey}:${mode}`}
                  mode="tools"
                  aggregatePoints={activity?.aggregate_series ?? []}
                  points={activity?.series ?? []}
                  items={activity?.items ?? []}
                  compositionIds={activity?.selected_series_ids ?? []}
                  selectedIds={selectedSeriesIds}
                  timeRange={timeRange}
                  loading={activityLoading}
                  onSelectedIdsChange={setSeriesIds}
                />
              ) : (
                <SkillActivityComparisonChart
                  key={`${filterScopeKey}:${mode}`}
                  aggregatePoints={activity?.aggregate_series ?? []}
                  points={activity?.series ?? []}
                  items={activity?.items ?? []}
                  compositionIds={activity?.selected_series_ids ?? []}
                  selectedIds={selectedSeriesIds}
                  timeRange={timeRange}
                  loading={activityLoading}
                  viewMode={skillActivityView}
                  onSelectedIdsChange={setSeriesIds}
                />
              )}
            </div>
          </Panel>
        </>
      )}

      {inventoryResource.error && inventory ? (
        <ActivityErrorBanner message={inventoryResource.error} />
      ) : null}
      <ToolSkillInventory
        mode={mode}
        rows={rows}
        totalCount={inventory?.total_items ?? 0}
        loading={inventoryResource.isLoading && !inventory}
        error={inventoryResource.error}
        page={requestedPage}
        pageCount={pageCount}
        sort={sort}
        searchQuery={searchQuery}
        onSearchQueryChange={(query) => {
          setSearchQuery(query);
          setRequestedPage(1);
          closeDetail();
        }}
        onSort={handleSort}
        onPreviousPage={() => {
          setRequestedPage((page) => Math.max(1, page - 1));
          closeDetail();
        }}
        onNextPage={() => {
          setRequestedPage((page) => Math.min(pageCount, page + 1));
          closeDetail();
        }}
        onSelect={(row, trigger) => {
          detailTriggerRef.current = trigger;
          setSelectedId(row.capability_id);
        }}
      />

      <ToolSkillDetailSheet
        organizationId={organizationId}
        mode={mode}
        item={selectedItem}
        detail={detailResource.data}
        totalUses={activity?.total_uses ?? 0}
        filters={filters}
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
        refreshVersion={refreshVersion}
        trackActivityRequest={trackActivityRequest}
      />
    </div>
  );
}
