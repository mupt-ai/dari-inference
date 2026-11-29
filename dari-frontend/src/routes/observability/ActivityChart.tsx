import { useMemo, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import type { RoutingActivitySeriesPoint } from "@/lib/routingActivity";
import {
  formatNumber,
  formatUsd,
} from "@/routes/observability/activityMetrics";
import {
  activityGroupByLabels,
  activityMetricLabels,
  activityMetricValue,
  seriesGroupLabel,
  type ActivityGroupBy,
  type ActivityMetric,
} from "@/routes/observability/activityModelMix";
import {
  buildTimeBuckets,
  chartTickInterval,
  timeBucketIndex,
} from "@/routes/observability/timeSeries";
import type { TimeRange } from "@/routes/observability/types";
import { cn } from "@/lib/utils";

type ChartRow = {
  key: string;
  label: string;
  tooltipLabel: string;
} & Record<string, string | number>;

export function ActivityChart({
  series,
  timeRange,
  title,
  groups,
  hidden,
  groupBy,
  onGroupByChange,
  metric,
  onMetricChange,
}: {
  series: RoutingActivitySeriesPoint[];
  timeRange: TimeRange;
  title: string;
  /** The series to stack, first on top, each with its color. */
  groups: ReadonlyArray<{ label: string; color: string }>;
  hidden: string[];
  groupBy: ActivityGroupBy;
  onGroupByChange: (groupBy: ActivityGroupBy) => void;
  metric: ActivityMetric;
  onMetricChange: (metric: ActivityMetric) => void;
}) {
  const [hoveredSegmentKey, setHoveredSegmentKey] = useState<string | null>(
    null,
  );
  const formatter =
    metric === "spend"
      ? (value: number) => formatUsd(value, true)
      : formatNumber;
  const visibleKey = JSON.stringify(
    groups
      .filter((group) => !hidden.includes(group.label))
      .map((group) => [group.label, group.color]),
  );
  const {
    rows,
    segmentSlots,
    tickInterval,
  } = useMemo(() => {
    const visible = JSON.parse(visibleKey) as Array<[string, string]>;
    const slotByLabel = new Map(
      visible.map(([label], index) => [label, index]),
    );
    const buckets = buildTimeBuckets(timeRange, "activity");
    const pointsBySlot = buckets.map(() =>
      visible.map(() => [] as RoutingActivitySeriesPoint[]),
    );
    for (const point of series) {
      const slot = slotByLabel.get(seriesGroupLabel(point, groupBy));
      const bucketIndex = timeBucketIndex(point.bucket_start, buckets);
      if (slot !== undefined && bucketIndex !== null) {
        pointsBySlot[bucketIndex][slot].push(point);
      }
    }
    const chartRows: ChartRow[] = buckets.map((bucket, bucketIndex) => {
      const row: ChartRow = {
        key: bucket.key,
        label: bucket.label,
        tooltipLabel: bucket.tooltipLabel,
      };
      visible.forEach(([label, color], index) => {
        row[`slot${index}`] =
          activityMetricValue(pointsBySlot[bucketIndex][index], metric) ?? 0;
        row[`slot${index}Model`] = label;
        row[`slot${index}Color`] = color;
      });
      return row;
    });
    return {
      rows: chartRows,
      segmentSlots: visible.map((_, index) => index),
      tickInterval: chartTickInterval(chartRows.length),
    };
  }, [groupBy, metric, series, timeRange, visibleKey]);

  return (
    <div className="flex h-full min-h-72 flex-col">
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-3">
        <h2 className="shrink-0 text-base font-medium">{title}</h2>
        <div className="flex flex-wrap gap-2">
          <ChartSegments
            label="Chart series"
            options={activityGroupByLabels}
            value={groupBy}
            onChange={onGroupByChange}
          />
          <ChartSegments
            label="Chart metric"
            options={activityMetricLabels}
            value={metric}
            onChange={onMetricChange}
          />
        </div>
      </div>

      <div
        className="mt-4 min-h-56 min-w-0 flex-1 select-none"
        onMouseDown={(event) => event.preventDefault()}
      >
        <ResponsiveContainer width="100%" height="100%">
          <BarChart
            // Recharts registers stack layers on mount, so order changes must remount.
            key={visibleKey}
            data={rows}
            margin={{ top: 8, right: 4, bottom: 0, left: 0 }}
          >
            <CartesianGrid
              stroke="hsl(var(--border))"
              vertical={false}
            />
            <XAxis
              dataKey="label"
              interval={tickInterval}
              minTickGap={12}
              tick={{ fill: "hsl(var(--faint))", fontSize: 11 }}
              tickLine={false}
              axisLine={{ stroke: "hsl(var(--border))" }}
            />
            <YAxis
              width={56}
              tickCount={5}
              tickFormatter={formatter}
              tick={{ fill: "hsl(var(--faint))", fontSize: 11 }}
              tickLine={false}
              axisLine={false}
            />
            <Tooltip
              cursor={{ fill: "hsl(var(--foreground) / 0.05)" }}
              content={
                <ChartTooltip
                  formatter={formatter}
                  hoveredSegmentKey={hoveredSegmentKey}
                />
              }
            />
            {[...segmentSlots].reverse().map((slot) => (
              <Bar
                key={slot}
                dataKey={`slot${slot}`}
                stackId="models"
                stroke="hsl(var(--card))"
                strokeWidth={1}
                isAnimationActive={false}
              >
                {rows.map((row) => {
                  const segmentKey = `${row.key}:slot${slot}`;
                  return (
                    <Cell
                      key={row.key}
                      fill={String(
                        row[`slot${slot}Color`] ??
                          "hsl(var(--muted-foreground))",
                      )}
                      onMouseEnter={() => setHoveredSegmentKey(segmentKey)}
                      onMouseLeave={() => setHoveredSegmentKey(null)}
                    />
                  );
                })}
              </Bar>
            ))}
          </BarChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

function ChartSegments<T extends string>({
  label,
  options,
  value,
  onChange,
}: {
  label: string;
  options: Record<T, string>;
  value: T;
  onChange: (value: T) => void;
}) {
  return (
    <div
      className="inline-flex shrink-0 self-start overflow-hidden rounded-md border border-input bg-background"
      role="group"
      aria-label={label}
    >
      {(Object.keys(options) as T[]).map((option, index) => (
        <button
          key={option}
          type="button"
          onClick={() => onChange(option)}
          aria-pressed={value === option}
          className={cn(
            "h-7 px-2 text-xs focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
            index > 0 && "border-l border-border",
            value === option
              ? "bg-foreground text-background"
              : "text-muted-foreground hover:text-foreground",
          )}
        >
          {options[option]}
        </button>
      ))}
    </div>
  );
}

function ChartTooltip({
  active,
  label,
  payload,
  formatter,
  hoveredSegmentKey,
}: {
  active?: boolean;
  label?: string;
  payload?: Array<{
    color?: string;
    dataKey?: string | number;
    name?: string;
    payload?: ChartRow;
    value?: number | string;
  }>;
  formatter: (value: number) => string;
  hoveredSegmentKey: string | null;
}) {
  const visible = (payload?.filter((item) => Number(item.value) > 0) ?? [])
    .slice()
    .sort(
      (left, right) =>
        slotIndex(left.dataKey ?? left.name) -
        slotIndex(right.dataKey ?? right.name),
    );
  if (!active || visible.length === 0) return null;
  return (
    <div className="min-w-52 rounded-lg border border-border bg-popover p-3 text-xs shadow-lg shadow-black/40">
      <div className="mb-2 font-medium text-foreground">
        {String(payload?.[0]?.payload?.tooltipLabel ?? label ?? "")}
      </div>
      <div className="space-y-1.5">
        {visible.map((item) => {
          const slot = String(item.dataKey ?? item.name ?? "");
          const model = String(
            item.payload?.[`${slot}Model`] ?? item.name ?? "Model",
          );
          const color = String(
            item.payload?.[`${slot}Color`] ?? item.color ?? "",
          );
          const isHovered =
            hoveredSegmentKey === `${String(item.payload?.key ?? "")}:${slot}`;
          return (
            <div key={slot} className="flex items-center justify-between gap-5">
              <span className="flex min-w-0 items-center gap-2">
                <span
                  className="size-2 shrink-0"
                  style={{ backgroundColor: color }}
                />
                <span
                  className={cn(
                    "max-w-44 truncate text-muted-foreground",
                    isHovered && "text-brand",
                  )}
                >
                  {model}
                </span>
              </span>
              <span className="shrink-0 tabular-nums text-foreground">
                {formatter(Number(item.value))}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function slotIndex(value: string | number | undefined): number {
  const match = /^slot(\d+)$/.exec(String(value ?? ""));
  return match ? Number(match[1]) : Number.MAX_SAFE_INTEGER;
}
