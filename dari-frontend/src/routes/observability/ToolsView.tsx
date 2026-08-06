import { useDeferredValue, useEffect, useRef, useState } from "react";
import { Activity, BookOpen, Wrench } from "lucide-react";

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
const INVENTORY_PAGE_SIZE = 20;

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
  const deferredSearchQuery = useDeferredValue(searchQuery.trim());
  const [sort, setSort] = useState<InventorySort>(DEFAULT_SORT);
  const [requestedPage, setRequestedPage] = useState(1);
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
  const inventoryScopeKey = JSON.stringify([
    filterScopeKey,
    mode,
    sourceProtocols,
    deferredSearchQuery,
    sort,
    requestedPage,
  ]);
  const inventoryResource =
    useScopedActivityResource<RoutingToolSkillInventoryPage>(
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
    null;
  const selectedSeriesIds = seriesIds ?? activity?.selected_series_ids ?? [];
  const isTools = mode === "tools";
  const itemNoun = isTools ? "Tools" : "Skills";
  const usageNoun = isTools ? "Tool Calls" : "Skill Uses";
  const topItem = activity?.items[0] ?? null;
  const activityLoading = activityResource.isLoading && !activity;

  const closeDetail = () => setSelectedId(null);
  const resetScope = () => {
    setSeriesIds(null);
    closeDetail();
  };

  useEffect(() => {
    resetScope();
    setRequestedPage(1);
  }, [filterScopeKey]);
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
                value: activityLoading ? (
                  <Skeleton className="h-7 w-16" />
                ) : (
                  String(activity?.total_uses ?? 0)
                ),
                detail: isTools
                  ? "Model-Emitted Calls"
                  : "Explicit Skill Invocations",
                icon: isTools ? Wrench : BookOpen,
              },
              {
                label: `Active ${itemNoun}`,
                value: activityLoading ? (
                  <Skeleton className="h-7 w-16" />
                ) : (
                  String(activity?.total_items ?? 0)
                ),
                detail: isTools
                  ? "Tools With At Least One Call"
                  : "Skills With At Least One Invocation",
                icon: Activity,
              },
              {
                label: `Top ${isTools ? "Tool" : "Skill"} Share`,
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
                  : topItem?.observed_name ?? `No ${itemNoun}`,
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
