import { BookOpen, Wrench } from "lucide-react";

import { Button } from "@/components/ui/button";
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
  formatSkillActivityCounts,
  formatShortDate,
} from "@/routes/observability/activityMetrics";
import { SortableTableHeader } from "@/routes/observability/SortableTableHeader";

export type InventorySortColumn = "name" | "uses" | "file_reads" | "latest";

export type InventorySort = {
  column: InventorySortColumn;
  direction: "asc" | "desc";
};

export function ToolSkillInventory({
  mode,
  rows,
  totalCount,
  loading,
  error,
  page,
  pageCount,
  sort,
  searchQuery,
  onSearchQueryChange,
  onSort,
  onPreviousPage,
  onNextPage,
  onSelect,
}: {
  mode: RoutingToolSkillMode;
  rows: RoutingToolSkillItem[];
  totalCount: number;
  loading: boolean;
  error: string | null;
  page: number;
  pageCount: number;
  sort: InventorySort;
  searchQuery: string;
  onSearchQueryChange: (query: string) => void;
  onSort: (column: InventorySortColumn) => void;
  onPreviousPage: () => void;
  onNextPage: () => void;
  onSelect: (row: RoutingToolSkillItem, trigger: HTMLButtonElement) => void;
}) {
  const isTools = mode === "tools";
  const noun = isTools ? "Tools" : "Skills";
  const useLabel = isTools ? "Calls" : "Uses";
  const Icon = isTools ? Wrench : BookOpen;
  const evidenceNoteId = `${mode}-activity-evidence-note`;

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
        {!isTools ? (
          <p
            id={evidenceNoteId}
            className="mt-2 text-[11px] text-muted-foreground"
          >
            Skill file reads usually mean the skill was loaded and likely used;
            only explicit activations count as confirmed uses.
          </p>
        ) : null}
      </div>

      <div className="overflow-x-auto">
        <table
          className="w-full table-fixed text-left text-xs"
          aria-describedby={isTools ? undefined : evidenceNoteId}
        >
          <caption className="sr-only">
            {noun} ranked by observed usage in the selected date range.
          </caption>
          <colgroup>
            <col className={isTools ? "w-[72%] sm:w-[42%]" : "w-[58%] sm:w-[34%]"} />
            <col className={isTools ? "w-[28%] sm:w-[13%]" : "w-[21%] sm:w-[10%]"} />
            {!isTools ? <col className="w-[21%] sm:w-[12%]" /> : null}
            <col className={isTools ? "hidden w-[27%] md:table-column" : "hidden w-[26%] md:table-column"} />
            <col className={isTools ? "hidden w-[18%] sm:table-column" : "hidden w-[18%] sm:table-column"} />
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
              {!isTools ? (
                <SortableTableHeader
                  label="File Reads"
                  column="file_reads"
                  sort={sort}
                  defaultDirection="desc"
                  align="right"
                  onSort={onSort}
                />
              ) : null}
              <th
                scope="col"
                className="hidden px-4 py-2 font-normal md:table-cell"
              >
                {isTools ? "Most Used By" : "Most Activity By"}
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
                  {!isTools ? (
                    <td className="px-4 py-3">
                      <Skeleton className="ml-auto h-4 w-8" />
                    </td>
                  ) : null}
                  <td className="hidden px-4 py-3 md:table-cell">
                    <Skeleton className="h-7 w-32" />
                  </td>
                  <td className="hidden px-4 py-3 sm:table-cell">
                    <Skeleton className="ml-auto h-4 w-24" />
                  </td>
                </tr>
              ))
            ) : error && rows.length === 0 ? (
              <tr>
                <td colSpan={isTools ? 4 : 5} className="px-4 py-12 text-center">
                  <p className="text-sm text-destructive">
                    {noun} Could Not Be Loaded
                  </p>
                  <p className="mt-1 text-xs text-muted-foreground">{error}</p>
                </td>
              </tr>
            ) : rows.length === 0 ? (
              <tr>
                <td colSpan={isTools ? 4 : 5} className="px-4 py-12 text-center">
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
                      </span>
                    </button>
                  </td>
                  <td className="px-4 py-3 text-right text-xs tabular-nums">
                    {row.uses}
                  </td>
                  {!isTools ? (
                    <td className="px-4 py-3 text-right text-xs tabular-nums">
                      {row.file_reads}
                    </td>
                  ) : null}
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
                          {isTools
                            ? `${row.top_identity.uses} ${row.top_identity.uses === 1 ? "Call" : "Calls"}`
                            : formatSkillActivityCounts(
                                row.top_identity.uses,
                                row.top_identity.file_reads,
                              )}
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

      {!loading && totalCount > 0 && pageCount > 1 ? (
        <div className="flex justify-center border-t border-border px-3 py-2 text-xs text-muted-foreground">
          <nav
            aria-label={`${noun} Pagination`}
            className="flex items-center gap-3"
          >
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="min-h-11"
              disabled={page === 1}
              onClick={onPreviousPage}
            >
              Previous
            </Button>
            <span className="whitespace-nowrap tabular-nums text-foreground">
              Page {page} of {pageCount}
            </span>
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="min-h-11"
              disabled={page === pageCount}
              onClick={onNextPage}
            >
              Next
            </Button>
          </nav>
        </div>
      ) : null}
    </Panel>
  );
}
