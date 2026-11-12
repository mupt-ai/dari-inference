import type { ReactNode } from "react";
import type { LucideIcon } from "lucide-react";

import { HelpTooltip } from "@/components/EvalFormSections";
import { formatNumber } from "@/routes/observability/activityMetrics";
import { cn } from "@/lib/utils";

export function SectionHeader({
  title,
  description,
  action,
}: {
  title: string;
  description?: string;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
      <div className="min-w-0">
        <h2 className="inline-flex items-center gap-1.5 text-base font-medium text-balance">
          {title}
          {description ? (
            <HelpTooltip label={`About ${title}`}>{description}</HelpTooltip>
          ) : null}
        </h2>
      </div>
      {action ? <div className="shrink-0">{action}</div> : null}
    </div>
  );
}

export function MetricBand({
  metrics,
  className,
}: {
  metrics: Array<{
    label: string;
    value: ReactNode;
    detail?: string;
    tone?: "default" | "good" | "bad";
    icon?: LucideIcon;
  }>;
  className?: string;
}) {
  const columnClass = {
    1: "xl:grid-cols-1",
    2: "xl:grid-cols-2",
    3: "xl:grid-cols-3",
    4: "xl:grid-cols-4",
    5: "xl:grid-cols-5",
    6: "xl:grid-cols-6",
  }[Math.min(metrics.length, 6) as 1 | 2 | 3 | 4 | 5 | 6];

  return (
    <dl
      className={cn(
        "grid gap-px border border-border bg-border sm:grid-cols-2",
        columnClass,
        className,
      )}
    >
      {metrics.map((metric) => {
        const Icon = metric.icon;
        return (
          <div key={metric.label} className="min-w-0 bg-card px-4 py-3">
            <dt className="flex min-w-0 items-center gap-2 text-xs text-muted-foreground">
              {Icon ? <Icon className="size-3.5 shrink-0 text-faint" /> : null}
              <span className="truncate">{metric.label}</span>
            </dt>
            <dd
              className={cn(
                "mt-1.5 text-2xl font-medium tabular-nums tracking-[-0.03em]",
                metric.tone === "good" && "text-brand",
                metric.tone === "bad" && "text-red-400"
              )}
            >
              {metric.value}
            </dd>
            {metric.detail ? (
              <div className="mt-1 text-xs text-muted-foreground">
                {metric.detail}
              </div>
            ) : null}
          </div>
        );
      })}
    </dl>
  );
}

export function Panel({
  children,
  className,
}: {
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={cn("border border-border bg-card", className)}>
      {children}
    </section>
  );
}

export function ActivityErrorBanner({ message }: { message: string }) {
  return (
    <div
      role="alert"
      className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-xs text-destructive"
    >
      {message}
    </div>
  );
}

export function HorizontalBars({
  rows,
  valueFormatter = formatNumber,
  selectedValues,
  onToggle,
}: {
  rows: Array<{
    id?: string;
    label: string;
    value: number;
    color?: string;
    detail?: string;
  }>;
  valueFormatter?: (value: number) => string;
  selectedValues?: string[];
  onToggle?: (value: string) => void;
}) {
  const max = Math.max(1, ...rows.map((row) => row.value));
  return (
    <div className="space-y-3">
      {rows.map((row) => {
        const rowValue = row.id ?? row.label;
        const selected = selectedValues?.includes(rowValue) ?? true;
        const toggleable = Boolean(onToggle && selectedValues);
        return (
          <div
            key={rowValue}
            className="grid grid-cols-[minmax(0,1fr)_5rem] gap-3"
          >
            <div className="min-w-0">
              <div className="mb-1 flex min-w-0 items-center justify-between gap-3 text-xs">
                <span className="truncate text-foreground" title={row.label}>
                  {row.label}
                </span>
                {row.detail ? (
                  <span className="shrink-0 text-muted-foreground">
                    {row.detail}
                  </span>
                ) : null}
              </div>
              <div className="flex items-center gap-2">
                {toggleable ? (
                  <button
                    type="button"
                    onClick={() => onToggle?.(rowValue)}
                    aria-label={`${selected ? "Hide" : "Show"} ${row.label}`}
                    aria-pressed={selected}
                    className="inline-flex size-5 shrink-0 items-center justify-center focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                  >
                    <span
                      className="inline-flex size-3.5 rounded-[3px] border p-[2px]"
                      style={{
                        borderColor:
                          row.color ?? "hsl(var(--muted-foreground))",
                      }}
                    >
                      <span
                        className="block size-full rounded-[1px]"
                        style={{
                          backgroundColor: selected
                            ? row.color ?? "hsl(var(--brand))"
                            : "transparent",
                        }}
                      />
                    </span>
                  </button>
                ) : null}
                <div className="h-1.5 min-w-0 flex-1 overflow-hidden rounded-full bg-muted">
                  <div
                    className={cn("h-full rounded-full", !selected && "opacity-0")}
                    style={{
                      width: `${Math.max(2, (row.value / max) * 100)}%`,
                      backgroundColor: row.color ?? "hsl(var(--brand))",
                    }}
                  />
                </div>
              </div>
            </div>
            <div className="self-end text-right text-xs tabular-nums text-foreground">
              {valueFormatter(row.value)}
            </div>
          </div>
        );
      })}
    </div>
  );
}

export function EmptyState({
  title,
  description,
}: {
  title: string;
  description: string;
}) {
  return (
    <div className="flex min-h-52 flex-col items-center justify-center border border-dashed border-border px-6 text-center">
      <div className="text-sm font-medium">{title}</div>
      <p className="mt-1 max-w-md text-xs leading-5 text-muted-foreground text-pretty">
        {description}
      </p>
    </div>
  );
}
