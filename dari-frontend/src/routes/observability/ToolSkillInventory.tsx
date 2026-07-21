import { BookOpen, Wrench } from "lucide-react";

import { Skeleton } from "@/components/ui/skeleton";
import type {
  RoutingToolSkillItem,
  RoutingToolSkillMode,
} from "@/lib/routingToolSkills";
import { cn } from "@/lib/utils";
import { Panel } from "@/routes/observability/activityComponents";
import { ActivitySearchField } from "@/routes/observability/ActivitySearchField";
import {
  formatNumber,
  formatShortDate,
} from "@/routes/observability/activityMetrics";
import { SortableTableHeader } from "@/routes/observability/SortableTableHeader";

export type InventorySortColumn = "name" | "uses" | "latest";

export type InventorySort = {
  column: InventorySortColumn;
  direction: "asc" | "desc";
};

export function ToolSkillInventory({
  mode,
  rows,
  totalCount,
  loading,
  sort,
  searchQuery,
  onSearchQueryChange,
  onSort,
  onSelect,
}: {
  mode: RoutingToolSkillMode;
  rows: RoutingToolSkillItem[];
  totalCount: number;
  loading: boolean;
  sort: InventorySort;
  searchQuery: string;
  onSearchQueryChange: (query: string) => void;
  onSort: (column: InventorySortColumn) => void;
  onSelect: (row: RoutingToolSkillItem, trigger: HTMLButtonElement) => void;
}) {
  const isTools = mode === "tools";
  const noun = isTools ? "Tools" : "Skills";
  const useLabel = isTools ? "Calls" : "Uses";
  const Icon = isTools ? Wrench : BookOpen;

  return (
    <Panel>
      <div className="border-b border-border p-4">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
          <ActivitySearchField
            id={`${mode}-activity-search`}
            label={`Search ${noun.toLowerCase()}`}
            value={searchQuery}
            onValueChange={onSearchQueryChange}
            placeholder={`Search ${noun}…`}
            className="lg:max-w-2xl"
          />
          <p className="shrink-0 text-xs tabular-nums text-muted-foreground">
            {loading
              ? "Loading…"
              : `Showing ${formatNumber(rows.length)} of ${formatNumber(totalCount)}`}
          </p>
        </div>
      </div>

      <div className="overflow-x-auto">
        <table className="w-full table-fixed text-left text-xs">
          <caption className="sr-only">
            {noun} ranked by observed usage in the selected date range.
          </caption>
          <colgroup>
            <col className="w-[72%] sm:w-[42%]" />
            <col className="w-[28%] sm:w-[13%]" />
            <col className="hidden w-[27%] md:table-column" />
            <col className="hidden w-[18%] sm:table-column" />
          </colgroup>
          <thead className="border-b border-border bg-muted/20 text-[11px] text-muted-foreground">
            <tr>
              <SortableTableHeader
                label={isTools ? "Tool" : "Skill"}
                column="name"
                sort={sort}
                defaultDirection="asc"
                onSort={onSort}
              />
              <SortableTableHeader
                label={useLabel}
                column="uses"
                sort={sort}
                defaultDirection="desc"
                align="right"
                onSort={onSort}
              />
              <th
                scope="col"
                className="hidden px-4 py-2 font-normal md:table-cell"
              >
                Most Used By
              </th>
              <SortableTableHeader
                label="Latest"
                column="latest"
                sort={sort}
                defaultDirection="desc"
                align="right"
                className="hidden sm:table-cell"
                onSort={onSort}
              />
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {loading ? (
              Array.from({ length: 5 }, (_, index) => (
                <tr key={index}>
                  <td className="px-4 py-3">
                    <Skeleton className="h-7 w-48 max-w-full" />
                  </td>
                  <td className="px-4 py-3">
                    <Skeleton className="ml-auto h-4 w-8" />
                  </td>
                  <td className="hidden px-4 py-3 md:table-cell">
                    <Skeleton className="h-7 w-32" />
                  </td>
                  <td className="hidden px-4 py-3 sm:table-cell">
                    <Skeleton className="ml-auto h-4 w-24" />
                  </td>
                </tr>
              ))
            ) : rows.length === 0 ? (
              <tr>
                <td colSpan={4} className="px-4 py-12 text-center">
                  <p className="text-sm text-foreground">No Matching {noun}</p>
                </td>
              </tr>
            ) : (
              rows.map((row) => (
                <tr
                  key={row.capability_id}
                  className="group cursor-pointer hover:bg-muted/20"
                  onClick={(event) => {
                    const trigger =
                      event.currentTarget.querySelector<HTMLButtonElement>(
                        "[data-detail-trigger]",
                      );
                    if (trigger) onSelect(row, trigger);
                  }}
                >
                  <td className="min-w-0 px-4 py-3">
                    <button
                      type="button"
                      data-detail-trigger
                      onClick={(event) => {
                        event.stopPropagation();
                        onSelect(row, event.currentTarget);
                      }}
                      className="flex min-w-0 max-w-full items-center gap-2.5 text-left focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                    >
                      <span className="flex size-7 shrink-0 items-center justify-center border border-border bg-muted/30 text-muted-foreground">
                        <Icon className="size-3.5" aria-hidden="true" />
                      </span>
                      <span className="min-w-0">
                        <span
                          className={cn(
                            "block truncate text-foreground transition-colors group-hover:text-brand",
                            isTools && "font-mono text-[11px]"
                          )}
                          title={row.observed_name}
                        >
                          {row.observed_name}
                        </span>
                        {!isTools && row.capability_id !== row.observed_name ? (
                          <span
                            className="mt-0.5 block truncate font-mono text-[10px] text-muted-foreground transition-colors group-hover:text-brand"
                            title={row.capability_id}
                          >
                            {row.capability_id}
                          </span>
                        ) : null}
                      </span>
                    </button>
                  </td>
                  <td className="px-4 py-3 text-right text-xs tabular-nums">
                    {row.uses}
                  </td>
                  <td className="hidden min-w-0 px-4 py-3 md:table-cell">
                    {row.top_identity ? (
                      <div className="min-w-0">
                        <div
                          className="truncate text-foreground"
                          title={row.top_identity.name}
                        >
                          {row.top_identity.name}
                        </div>
                        <div className="mt-0.5 truncate text-[10px] text-muted-foreground">
                          {row.top_identity.uses}{" "}
                          {row.top_identity.uses === 1 ? "Use" : "Uses"}
                        </div>
                      </div>
                    ) : (
                      <span className="text-muted-foreground">None</span>
                    )}
                  </td>
                  <td className="hidden whitespace-nowrap px-4 py-3 text-right text-muted-foreground sm:table-cell">
                    {formatShortDate(row.latest_at)}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}

export function sortInventoryRows(
  rows: RoutingToolSkillItem[],
  sort: InventorySort
): RoutingToolSkillItem[] {
  return [...rows].sort((left, right) => {
    let comparison: number;
    switch (sort.column) {
      case "name":
        comparison = left.observed_name.localeCompare(right.observed_name);
        break;
      case "uses":
        comparison = left.uses - right.uses;
        break;
      case "latest":
        comparison = Date.parse(left.latest_at) - Date.parse(right.latest_at);
        break;
    }
    if (comparison !== 0) {
      return sort.direction === "asc" ? comparison : -comparison;
    }
    return left.observed_name.localeCompare(right.observed_name);
  });
}
