import { useEffect, useRef, useState } from "react";
import { RefreshCw } from "lucide-react";

import { Button } from "@/components/ui/button";
import { formatDateTime } from "@/lib/format";
import { cn } from "@/lib/utils";
import { ActivityFilterScroller } from "@/routes/observability/ActivityFilterScroller";
import { ActivityTabs } from "@/routes/observability/ActivityTabs";
import {
  Filters,
  type ObservabilityFilterOptions,
} from "@/routes/observability/Filters";
import type { DashboardFilters } from "@/routes/observability/types";

const MINIMUM_REFRESH_INDICATOR_MS = 1_000;

export function ActivityHeader({
  title = "Activity",
  organizationName,
  description,
  lastUpdatedAt,
  filters,
  filterOptions,
  onFiltersChange,
  isRefreshing,
  onRefresh,
  showSourceProtocols = false,
}: {
  title?: string;
  organizationName: string;
  description?: string;
  lastUpdatedAt: number | null;
  filters: DashboardFilters;
  filterOptions: ObservabilityFilterOptions;
  onFiltersChange: (filters: DashboardFilters) => void;
  isRefreshing: boolean;
  onRefresh: () => void;
  showSourceProtocols?: boolean;
}) {
  const [showRefreshIndicator, setShowRefreshIndicator] = useState(false);
  const refreshStartedAt = useRef<number | null>(null);
  const statusText = lastUpdatedAt
    ? `Updated ${formatDateTime(new Date(lastUpdatedAt).toISOString(), { seconds: true })}`
    : undefined;

  useEffect(() => {
    if (isRefreshing) {
      refreshStartedAt.current ??= Date.now();
      setShowRefreshIndicator(true);
      return;
    }

    if (refreshStartedAt.current === null) return;
    const remainingMs = Math.max(
      0,
      MINIMUM_REFRESH_INDICATOR_MS - (Date.now() - refreshStartedAt.current),
    );
    const timeout = window.setTimeout(() => {
      refreshStartedAt.current = null;
      setShowRefreshIndicator(false);
    }, remainingMs);
    return () => window.clearTimeout(timeout);
  }, [isRefreshing]);

  return (
    <>
      <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
        <div className="min-w-0">
          <h1 className="text-xl font-medium text-balance">{title}</h1>
          <p className="mt-1 max-w-3xl text-sm text-muted-foreground text-pretty">
            {description ?? `Routed model activity for ${organizationName}.`}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {statusText ? (
            <div className="text-left text-[10px] leading-5 text-muted-foreground lg:text-right">
              {statusText}
            </div>
          ) : null}
          <Button
            type="button"
            variant="outline"
            size="sm"
            aria-disabled={showRefreshIndicator}
            onClick={() => {
              if (!showRefreshIndicator) onRefresh();
            }}
            aria-label={showRefreshIndicator ? "Refreshing Activity" : "Refresh Activity"}
            title={showRefreshIndicator ? "Refreshing Activity" : "Refresh Activity"}
            className="shrink-0 gap-2 text-muted-foreground hover:text-foreground"
          >
            <RefreshCw
              className={cn(
                "size-3.5",
                showRefreshIndicator && "motion-safe:animate-spin",
              )}
              aria-hidden="true"
            />
            <span>Refresh</span>
          </Button>
        </div>
      </div>

      <div className="mt-5">
        <ActivityTabs />
        <ActivityFilterScroller>
          <Filters
            value={filters}
            onChange={onFiltersChange}
            options={filterOptions}
            placement="tab-line"
            showSourceProtocols={showSourceProtocols}
          />
        </ActivityFilterScroller>
      </div>
    </>
  );
}
