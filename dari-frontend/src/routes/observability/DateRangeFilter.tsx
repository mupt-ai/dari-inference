import { useMemo, useState, type FormEvent } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { CalendarDays, ChevronDown, X } from "lucide-react";

import { HelpTooltip } from "@/components/EvalFormSections";
import { Button } from "@/components/ui/button";
import {
  DIALOG_CONTENT_CLASS,
  DIALOG_OVERLAY_CLASS,
} from "@/components/ui/dialog-classes";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import type {
  DashboardFilters,
  DateRangePreset,
} from "@/routes/observability/types";
import { cn } from "@/lib/utils";

const presets: Array<{
  value: DateRangePreset;
  label: string;
}> = [
  { value: "15m", label: "Past 15 Minutes" },
  { value: "30m", label: "Past 30 Minutes" },
  { value: "1h", label: "Past 1 Hour" },
  { value: "3h", label: "Past 3 Hours" },
  { value: "1d", label: "Past 1 Day" },
  { value: "2d", label: "Past 2 Days" },
  { value: "1w", label: "Past 1 Week" },
  { value: "1mo", label: "Past 1 Month" },
  { value: "1y", label: "Past 1 Year" },
];

type DateRangeValue = Pick<
  DashboardFilters,
  "range" | "rangeStart" | "rangeEnd"
>;

export function DateRangeFilter({
  value,
  onChange,
  nowMs,
}: {
  value: DateRangeValue;
  onChange: (value: DateRangeValue) => void;
  nowMs?: number;
}) {
  const [customOpen, setCustomOpen] = useState(false);
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const selectedPreset = presets.find((preset) => preset.value === value.range);
  const triggerLabel =
    value.range === "custom"
      ? formatCustomRange(value.rangeStart, value.rangeEnd)
      : selectedPreset?.label ?? "Select Date Range";

  const openCustomRange = () => {
    const currentTime = nowMs ?? Date.now();
    const defaultStart =
      value.rangeStart ??
      new Date(currentTime - 7 * 24 * 60 * 60 * 1000).toISOString();
    const defaultEnd = value.rangeEnd ?? new Date(currentTime).toISOString();
    setStart(toDateTimeLocal(defaultStart));
    setEnd(toDateTimeLocal(defaultEnd));
    setCustomOpen(true);
  };

  const isValidRange = useMemo(
    () => Boolean(start && end && Date.parse(start) <= Date.parse(end)),
    [end, start]
  );

  const applyCustomRange = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!isValidRange) return;
    onChange({
      range: "custom",
      rangeStart: new Date(start).toISOString(),
      rangeEnd: new Date(end).toISOString(),
    });
    setCustomOpen(false);
  };

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            type="button"
            variant="outline"
            aria-label="Filter by date range"
            className="h-8 max-w-full justify-between gap-2 px-2 text-xs"
          >
            <span className="shrink-0 text-[11px] tabular-nums text-muted-foreground">
              {value.range === "custom" ? "Custom" : value.range}
            </span>
            <span className="h-4 border-l border-border" aria-hidden="true" />
            <span className="min-w-0 truncate text-left">{triggerLabel}</span>
            <ChevronDown className="size-3.5 shrink-0 text-muted-foreground" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-64">
          <div className="px-1 pb-1 pt-1">
            {presets.map((preset) => (
              <DropdownMenuItem
                key={preset.value}
                onSelect={() =>
                  onChange({
                    range: preset.value,
                    rangeStart: null,
                    rangeEnd: null,
                  })
                }
                className={cn(
                  "text-xs",
                  value.range === preset.value && "text-brand"
                )}
              >
                <span className="inline-flex h-[1.125rem] min-w-8 shrink-0 items-center justify-center border border-border bg-muted/40 px-1 text-[11px] tabular-nums text-muted-foreground">
                  {preset.value}
                </span>
                <span className="min-w-0 flex-1 truncate">{preset.label}</span>
              </DropdownMenuItem>
            ))}
          </div>
          <div className="mx-3 border-t border-border" />
          <div className="px-1 pb-1 pt-1">
            <DropdownMenuItem
              onSelect={openCustomRange}
              className={cn("text-xs", value.range === "custom" && "text-brand")}
            >
              <span className="flex w-8 shrink-0 justify-center">
                <CalendarDays className="size-3.5" />
              </span>
              <span>Custom Range...</span>
            </DropdownMenuItem>
          </div>
        </DropdownMenuContent>
      </DropdownMenu>

      <DialogPrimitive.Root open={customOpen} onOpenChange={setCustomOpen}>
        <DialogPrimitive.Portal>
          <DialogPrimitive.Overlay className={DIALOG_OVERLAY_CLASS} />
          <DialogPrimitive.Content
            aria-describedby={undefined}
            className={cn(
              DIALOG_CONTENT_CLASS,
              "max-w-md border border-border"
            )}
          >
            <div className="flex items-center justify-between gap-4">
              <div className="inline-flex items-center gap-1.5">
                <DialogPrimitive.Title className="text-base font-medium text-balance">
                  Custom Date Range
                </DialogPrimitive.Title>
                <HelpTooltip label="About Custom Date Range">
                  Include activity between two dates and times.
                </HelpTooltip>
              </div>
              <DialogPrimitive.Close asChild>
                <button
                  type="button"
                  aria-label="Close"
                  className="-my-1 -mr-2 inline-flex size-8 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                >
                  <X className="size-4" />
                </button>
              </DialogPrimitive.Close>
            </div>

            <form onSubmit={applyCustomRange} className="mt-5 space-y-4">
              <label className="block text-xs text-muted-foreground">
                Start
                <Input
                  type="datetime-local"
                  value={start}
                  onChange={(event) => setStart(event.target.value)}
                  className="mt-1.5 text-sm"
                  required
                />
              </label>
              <label className="block text-xs text-muted-foreground">
                End
                <Input
                  type="datetime-local"
                  value={end}
                  onChange={(event) => setEnd(event.target.value)}
                  className="mt-1.5 text-sm"
                  required
                />
              </label>
              {!isValidRange && start && end ? (
                <p className="text-xs text-destructive">
                  End must be after start.
                </p>
              ) : null}
              <div className="flex justify-end gap-2 pt-1">
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => setCustomOpen(false)}
                >
                  Cancel
                </Button>
                <Button type="submit" disabled={!isValidRange}>
                  Apply Range
                </Button>
              </div>
            </form>
          </DialogPrimitive.Content>
        </DialogPrimitive.Portal>
      </DialogPrimitive.Root>
    </>
  );
}

function toDateTimeLocal(value: string): string {
  const date = new Date(value);
  const local = new Date(date.getTime() - date.getTimezoneOffset() * 60_000);
  return local.toISOString().slice(0, 16);
}

function formatCustomRange(start: string | null, end: string | null): string {
  if (!start || !end) return "Custom Range";
  const formatter = new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
  return `${formatter.format(new Date(start))} – ${formatter.format(
    new Date(end)
  )}`;
}
