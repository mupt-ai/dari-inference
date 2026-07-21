import { ActivityTabs } from "@/routes/observability/ActivityTabs";
import {
  Filters,
  type ObservabilityFilterOptions,
} from "@/routes/observability/Filters";
import type { DashboardFilters } from "@/routes/observability/types";

export function ActivityHeader({
  title = "Activity",
  organizationName,
  description,
  statusText,
  filters,
  filterOptions,
  onFiltersChange,
}: {
  title?: string;
  organizationName: string;
  description?: string;
  statusText?: string;
  filters: DashboardFilters;
  filterOptions: ObservabilityFilterOptions;
  onFiltersChange: (filters: DashboardFilters) => void;
}) {
  return (
    <>
      <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
        <div className="min-w-0">
          <h1 className="text-xl font-medium text-balance">{title}</h1>
          <p className="mt-1 max-w-3xl text-sm text-muted-foreground text-pretty">
            {description ?? `Routed model activity for ${organizationName}.`}
          </p>
        </div>
        {statusText ? (
          <div className="shrink-0 text-left text-[10px] leading-5 text-muted-foreground lg:text-right">
            {statusText}
          </div>
        ) : null}
      </div>

      <div className="mt-5">
        <ActivityTabs />
        <div className="overflow-x-auto border-b border-border [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
          <Filters
            value={filters}
            onChange={onFiltersChange}
            options={filterOptions}
            placement="tab-line"
          />
        </div>
      </div>
    </>
  );
}
