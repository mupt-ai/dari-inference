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
  sum,
  unique,
} from "@/routes/observability/activityMetrics";
import { modelColor } from "@/routes/observability/modelColors";
import {
  buildTimeBuckets,
  chartTickInterval,
  timeBucketIndex,
} from "@/routes/observability/timeSeries";
import type { TimeRange } from "@/routes/observability/types";
import { cn } from "@/lib/utils";

type Metric = "messages" | "tokens" | "spend";
type ChartRow = {
  key: string;
  label: string;
  tooltipLabel: string;
} & Record<string, string | number>;

const metricLabels: Record<Metric, string> = {
  messages: "Messages Sent",
  tokens: "Tokens",
  spend: "Provider Spend",
};

const metricValue = (
  points: RoutingActivitySeriesPoint[],
  metric: Metric
): number | null => {
  if (metric === "messages") return sum(points.map((point) => point.messages_sent));
  if (metric === "tokens") return sum(points.map((point) => point.provider_total_tokens));
  const priced = points.flatMap((point) =>
    point.provider_spend_usd === null ? [] : [Number(point.provider_spend_usd)]
  );
  return priced.length > 0 ? sum(priced) : null;
};

export function ActivityChart({
  series,
  timeRange,
  hiddenModels,
}: {
  series: RoutingActivitySeriesPoint[];
  timeRange: TimeRange;
  hiddenModels: string[];
}) {
  const [metric, setMetric] = useState<Metric>("messages");
  const [hoveredSegmentKey, setHoveredSegmentKey] = useState<string | null>(
    null
  );
  const formatter =
    metric === "spend"
      ? (value: number) => formatUsd(value, true)
      : formatNumber;
  const { rows, segmentSlots, tickInterval } = useMemo(() => {
    const modelPoints = series.filter(
      (point) => !hiddenModels.includes(point.model)
    );
    const buckets = buildTimeBuckets(timeRange, "activity");
    const pointsByBucket = Array.from(
      { length: buckets.length },
      () => [] as RoutingActivitySeriesPoint[]
    );
    for (const point of modelPoints) {
      const bucketIndex = timeBucketIndex(point.bucket_start, buckets);
      if (bucketIndex !== null) pointsByBucket[bucketIndex].push(point);
    }
    let maxSegments = 0;
    const chartRows: ChartRow[] = buckets.map((bucket, bucketIndex) => {
      const row: ChartRow = {
        key: bucket.key,
        label: bucket.label,
        tooltipLabel: bucket.tooltipLabel,
      };
      const bucketPoints = pointsByBucket[bucketIndex];
      const segments = unique(bucketPoints.map((point) => point.model))
        .map((model) => ({
          model,
          value: metricValue(
            bucketPoints.filter((point) => point.model === model),
            metric
          ),
        }))
        .filter(
          (segment): segment is { model: string; value: number } =>
            segment.value !== null && segment.value > 0
        )
        .sort((left, right) => right.value - left.value);
      maxSegments = Math.max(maxSegments, segments.length);
      segments.forEach((segment, index) => {
        row[`slot${index}`] = segment.value;
        row[`slot${index}Model`] = segment.model;
        row[`slot${index}Color`] =
          modelColor(segment.model);
      });
      return row;
    });
    return {
      rows: chartRows,
      segmentSlots: Array.from({ length: maxSegments }, (_, index) => index),
      tickInterval: chartTickInterval(chartRows.length),
    };
  }, [hiddenModels, metric, series, timeRange]);

  return (
    <div className="flex h-full min-h-72 flex-col">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <h2 className="text-base font-medium text-balance">Usage & Spend</h2>
          <p className="mt-1 text-xs leading-5 text-muted-foreground">
            Activity broken down by selected model and selected time range.
          </p>
        </div>
        <div
          className="inline-flex shrink-0 self-start border border-border bg-background p-0.5"
          role="group"
          aria-label="Chart metric"
        >
          {(Object.keys(metricLabels) as Metric[]).map((option) => (
            <button
              key={option}
              type="button"
              onClick={() => setMetric(option)}
              aria-pressed={metric === option}
              className={cn(
                "h-7 px-2 text-[11px] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
                metric === option
                  ? "bg-foreground text-background"
                  : "text-muted-foreground hover:text-foreground"
              )}
            >
              {metricLabels[option]}
            </button>
          ))}
        </div>
      </div>

      <div className="mt-4 min-h-56 min-w-0 flex-1 select-none">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={rows} margin={{ top: 8, right: 4, bottom: 0, left: 0 }}>
            <CartesianGrid
              stroke="hsl(var(--border))"
              strokeDasharray="3 3"
              vertical
            />
            <XAxis
              dataKey="label"
              interval={tickInterval}
              minTickGap={12}
              tick={{ fill: "hsl(var(--muted-foreground))", fontSize: 10 }}
              tickLine={false}
              axisLine={{ stroke: "hsl(var(--border))" }}
            />
            <YAxis
              width={56}
              tickCount={5}
              tickFormatter={formatter}
              tick={{ fill: "hsl(var(--muted-foreground))", fontSize: 10 }}
              tickLine={false}
              axisLine={false}
            />
            <Tooltip
              cursor={{ fill: "hsl(var(--muted) / 0.25)" }}
              content={
                <ChartTooltip
                  formatter={formatter}
                  hoveredSegmentKey={hoveredSegmentKey}
                />
              }
            />
            {segmentSlots.map((slot) => (
              <Bar
                key={slot}
                dataKey={`slot${slot}`}
                stackId="models"
                isAnimationActive={false}
              >
                {rows.map((row) => {
                  const segmentKey = `${row.key}:slot${slot}`;
                  return (
                    <Cell
                      key={row.key}
                      fill={String(
                        row[`slot${slot}Color`] ??
                          "hsl(var(--muted-foreground))"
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
  const visible = payload?.filter((item) => Number(item.value) > 0) ?? [];
  if (!active || visible.length === 0) return null;
  return (
    <div className="min-w-52 border border-border bg-popover p-3 text-xs shadow-lg">
      <div className="mb-2 font-medium text-foreground">
        {String(payload?.[0]?.payload?.tooltipLabel ?? label ?? "")}
      </div>
      <div className="space-y-1.5">
        {visible.map((item) => {
          const slot = String(item.dataKey ?? item.name ?? "");
          const model = String(
            item.payload?.[`${slot}Model`] ?? item.name ?? "Model"
          );
          const color = String(item.payload?.[`${slot}Color`] ?? item.color ?? "");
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
                    isHovered && "text-brand"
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
