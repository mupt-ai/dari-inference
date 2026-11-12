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

import { HelpTooltip } from "@/components/EvalFormSections";
import type { RoutingActivitySeriesPoint } from "@/lib/routingActivity";
import {
  formatNumber,
  formatUsd,
  unique,
} from "@/routes/observability/activityMetrics";
import {
  activityMetricLabels,
  activityMetricValue,
  seriesRouteLabel,
  type ActivityMetric,
} from "@/routes/observability/activityModelMix";
import { modelColorMap } from "@/routes/observability/modelColors";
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
  hiddenModels,
  title = "Usage & Spend",
  description = null,
  modelOrder,
  modelColors,
  metric,
  onMetricChange,
}: {
  series: RoutingActivitySeriesPoint[];
  timeRange: TimeRange;
  hiddenModels: string[];
  title?: string;
  description?: string | null;
  modelOrder?: string[];
  modelColors?: Map<string, string>;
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
  const {
    rows,
    segmentSlots,
    stackOrderKey,
    tickInterval,
  } = useMemo(() => {
    const fallbackOrder = modelsByAverageDailyMessages(series, timeRange);
    const availableModels = new Set(fallbackOrder);
    const orderedModels = modelOrder
      ? [
          ...modelOrder.filter((model) => availableModels.has(model)),
          ...fallbackOrder.filter((model) => !modelOrder.includes(model)),
        ]
      : fallbackOrder;
    const colors = modelColors ?? modelColorMap(orderedModels);
    const visible = orderedModels.filter(
      (model) => !hiddenModels.includes(model),
    );
    const modelPoints = series.filter(
      (point) => !hiddenModels.includes(seriesRouteLabel(point)),
    );
    const buckets = buildTimeBuckets(timeRange, "activity");
    const pointsByBucket = Array.from(
      { length: buckets.length },
      () => [] as RoutingActivitySeriesPoint[],
    );
    for (const point of modelPoints) {
      const bucketIndex = timeBucketIndex(point.bucket_start, buckets);
      if (bucketIndex !== null) pointsByBucket[bucketIndex].push(point);
    }
    const chartRows: ChartRow[] = buckets.map((bucket, bucketIndex) => {
      const row: ChartRow = {
        key: bucket.key,
        label: bucket.label,
        tooltipLabel: bucket.tooltipLabel,
      };
      const bucketPoints = pointsByBucket[bucketIndex];
      visible.forEach((model, index) => {
        row[`slot${index}`] =
          activityMetricValue(
            bucketPoints.filter((point) => seriesRouteLabel(point) === model),
            metric,
          ) ?? 0;
        row[`slot${index}Model`] = model;
        row[`slot${index}Color`] = colors.get(model) ?? "";
      });
      return row;
    });
    return {
      rows: chartRows,
      segmentSlots: visible.map((_, index) => index),
      // Recharts registers stack layers on mount, so order changes must remount.
      stackOrderKey: JSON.stringify(visible),
      tickInterval: chartTickInterval(chartRows.length),
    };
  }, [hiddenModels, metric, modelColors, modelOrder, series, timeRange]);

  return (
    <div className="flex h-full min-h-72 flex-col">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <h2 className="inline-flex items-center gap-1.5 text-base font-medium text-balance">
            {title}
            {description ? (
              <HelpTooltip label={`About ${title}`}>{description}</HelpTooltip>
            ) : null}
          </h2>
        </div>
        <div
          className="inline-flex shrink-0 self-start overflow-hidden rounded-md border border-input bg-background"
          role="group"
          aria-label="Chart metric"
        >
          {(Object.keys(activityMetricLabels) as ActivityMetric[]).map(
            (option, index) => (
              <button
                key={option}
                type="button"
                onClick={() => onMetricChange(option)}
                aria-pressed={metric === option}
                className={cn(
                  "h-7 px-2 text-xs focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
                  index > 0 && "border-l border-border",
                  metric === option
                    ? "bg-foreground text-background"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                {activityMetricLabels[option]}
              </button>
            ),
          )}
        </div>
      </div>

      <div
        className="mt-4 min-h-56 min-w-0 flex-1 select-none"
        onMouseDown={(event) => event.preventDefault()}
      >
        <ResponsiveContainer width="100%" height="100%">
          <BarChart
            key={stackOrderKey}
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

function modelsByAverageDailyMessages(
  points: RoutingActivitySeriesPoint[],
  timeRange: TimeRange,
): string[] {
  const days = Math.max(
    (timeRange.endMs - timeRange.startMs) / 86_400_000,
    Number.EPSILON,
  );
  const averageByModel = new Map<string, number>();
  for (const point of points) {
    const label = seriesRouteLabel(point);
    averageByModel.set(
      label,
      (averageByModel.get(label) ?? 0) + point.messages_sent / days,
    );
  }
  return unique(points.map(seriesRouteLabel)).sort(
    (left, right) =>
      (averageByModel.get(right) ?? 0) -
        (averageByModel.get(left) ?? 0) || left.localeCompare(right),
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
