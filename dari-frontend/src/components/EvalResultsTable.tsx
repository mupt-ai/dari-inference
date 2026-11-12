import { useState } from "react";

import {
  SortableTableHeader,
  type TableSort,
  type TableSortDirection,
} from "@/components/SortableTableHeader";
import {
  formatCost,
  formatResultScore,
  sortEvalResultRows,
  type EvalResultRow,
  type EvalResultSortColumn,
} from "@/lib/evalResults";
import { thinkingLevelLabel } from "@/lib/reasoning";
import { cn } from "@/lib/utils";

const FIRST_DIRECTION: Record<EvalResultSortColumn, TableSortDirection> = {
  thinking: "desc",
  score: "desc",
  cost: "asc",
};

/**
 * Every scored model, best first, with bars so the table reads as a chart too. `activeId` and
 * `highlighted` come from the chart: the point under its pointer and the rows of the vendor chip
 * it highlights. Hovering a row reports it back through `onRowHover` to light up its point.
 */
export function EvalResultsTable({
  rows,
  minScore,
  maxScore,
  activeId,
  highlighted,
  onRowHover,
}: {
  rows: EvalResultRow[];
  minScore: number;
  maxScore: number;
  activeId: string | null;
  highlighted: ReadonlySet<string> | null;
  onRowHover: (id: string | null) => void;
}) {
  const [sort, setSort] = useState<TableSort<EvalResultSortColumn>>({
    column: "score",
    direction: "desc",
  });
  const toggle = (column: EvalResultSortColumn) =>
    setSort((current) =>
      current.column === column
        ? { column, direction: current.direction === "asc" ? "desc" : "asc" }
        : { column, direction: FIRST_DIRECTION[column] },
    );
  const sorted = sortEvalResultRows(rows, sort);
  const maxCost = Math.max(0.01, ...rows.map((row) => row.cost ?? 0));
  const scoreSpan = maxScore - minScore;

  return (
    <div className="overflow-x-auto border border-border">
      <table className="w-full min-w-[640px] text-left text-sm">
        <thead className="bg-muted/40 text-muted-foreground">
          <tr>
            <th scope="col" className="px-3 py-2 text-xs font-normal">
              Model
            </th>
            <SortableTableHeader
              column="thinking"
              label="Thinking"
              sort={sort}
              defaultDirection={FIRST_DIRECTION.thinking}
              onSort={toggle}
              className="w-32"
            />
            <SortableTableHeader
              column="score"
              label="Score"
              sort={sort}
              defaultDirection={FIRST_DIRECTION.score}
              onSort={toggle}
              className="w-56"
            />
            <SortableTableHeader
              column="cost"
              label="Cost / Task"
              sort={sort}
              defaultDirection={FIRST_DIRECTION.cost}
              onSort={toggle}
              className="w-56"
            />
          </tr>
        </thead>
        <tbody>
          {sorted.map((row) => (
            <tr
              key={row.id}
              onMouseEnter={() => onRowHover(row.id)}
              onMouseLeave={() => onRowHover(null)}
              className={cn(
                "border-t border-border transition-opacity",
                row.id === activeId
                  ? "bg-brand/10"
                  : highlighted === null
                    ? "hover:bg-muted/30"
                    : highlighted.has(row.id)
                      ? "bg-muted/30"
                      : "opacity-40",
              )}
            >
              <td className="px-3 py-2">
                <div className="flex min-w-0 items-baseline gap-2">
                  <span
                    aria-hidden="true"
                    className="size-2 shrink-0 self-center"
                    style={{ background: row.vendor.color }}
                  />
                  <span className="truncate font-medium" title={row.modelId}>
                    {row.label}
                  </span>
                  {row.onFrontier ? (
                    <span
                      className="shrink-0 rounded-sm bg-brand/10 px-1.5 py-px text-[11px] font-medium text-brand"
                      title="On the Pareto frontier"
                    >
                      Frontier
                    </span>
                  ) : null}
                </div>
                {row.notes ? (
                  <div className="mt-0.5 break-words pl-4 text-xs text-muted-foreground">
                    {row.notes}
                  </div>
                ) : null}
              </td>
              <td className="px-3 py-2 text-muted-foreground">
                {row.thinkingLevel ? thinkingLevelLabel(row.thinkingLevel) : "Any"}
              </td>
              <td className="px-3 py-2">
                <Bar
                  value={scoreSpan > 0 ? (row.score - minScore) / scoreSpan : 0}
                  label={formatResultScore(row.score)}
                  className="bg-foreground/70"
                />
              </td>
              <td className="px-3 py-2">
                {row.cost === null ? (
                  <span className="text-muted-foreground">—</span>
                ) : (
                  <Bar
                    value={row.cost / maxCost}
                    label={`${row.costEstimated ? "≈" : ""}${formatCost(row.cost)}`}
                    className="bg-muted-foreground/60"
                  />
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Bar({
  value,
  label,
  className,
}: {
  value: number;
  label: string;
  className: string;
}) {
  const width = Math.min(100, Math.max(2, value * 100));
  return (
    <span className="flex items-center gap-2">
      <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-muted">
        <span className={cn("block h-full", className)} style={{ width: `${width}%` }} />
      </span>
      <span className="w-16 text-right tabular-nums">{label}</span>
    </span>
  );
}
