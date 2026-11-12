import { ChevronsUpDown } from "lucide-react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export type TableSortDirection = "asc" | "desc";

export type TableSort<Column extends string> = {
  column: Column;
  direction: TableSortDirection;
};

export function SortableTableHeader<Column extends string>({
  column,
  label,
  sort,
  defaultDirection,
  align = "left",
  className,
  onSort,
}: {
  column: Column;
  label: string;
  sort: TableSort<Column>;
  defaultDirection: TableSortDirection;
  align?: "left" | "right";
  className?: string;
  onSort: (column: Column) => void;
}) {
  const active = sort.column === column;
  const nextDirection = active
    ? sort.direction === "asc"
      ? "desc"
      : "asc"
    : defaultDirection;

  return (
    <th
      scope="col"
      aria-sort={
        active
          ? sort.direction === "asc"
            ? "ascending"
            : "descending"
          : "none"
      }
      className={className}
    >
      <Button
        type="button"
        variant="ghost"
        size="sm"
        className={cn(
          "h-auto min-h-11 w-full gap-1 whitespace-normal rounded-none px-2 py-2 text-xs font-medium leading-4 text-faint hover:text-foreground",
          align === "right"
            ? "justify-end text-right"
            : "justify-start text-left",
        )}
        aria-label={`Sort by ${label}, ${nextDirection === "asc" ? "ascending" : "descending"}`}
        onClick={() => onSort(column)}
      >
        <span>{label}</span>
        <ChevronsUpDown
          className={cn(
            "size-3.5 shrink-0 opacity-50",
            active && "opacity-100",
            active &&
              sort.direction === "asc" &&
              "[&>path:first-child]:stroke-muted-foreground/30 [&>path:last-child]:stroke-brand",
            active &&
              sort.direction === "desc" &&
              "[&>path:first-child]:stroke-brand [&>path:last-child]:stroke-muted-foreground/30",
          )}
          aria-hidden="true"
        />
      </Button>
    </th>
  );
}
