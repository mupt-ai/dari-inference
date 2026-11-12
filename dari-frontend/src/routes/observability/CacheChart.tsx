import { useMemo, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { DatabaseZap } from "lucide-react";

import { HelpTooltip } from "@/components/EvalFormSections";
import type {
  RoutingActivitySeriesPoint,
  RoutingActivitySummary,
} from "@/lib/routingActivity";
import { formatNumber } from "@/routes/observability/activityMetrics";
import {
  buildTimeBuckets,
  chartTickInterval,
  timeBucketIndex,
} from "@/routes/observability/timeSeries";
import type { TimeRange } from "@/routes/observability/types";
import { cn } from "@/lib/utils";

type CacheRow = {
  key: string;
  label: string;
  tooltipLabel: string;
  cached: number;
  uncached: number;
};

export function CacheChart({
  series,
  summary,
  timeRange,
}: {
  series: RoutingActivitySeriesPoint[];
  summary: RoutingActivitySummary;
  timeRange: TimeRange;
}) {
  const [hoveredSegment, setHoveredSegment] = useState<
    "cached" | "uncached" | null
  >(null);
  const { rows, tickInterval } = useMemo(() => {
    const buckets = buildTimeBuckets(timeRange, "cache");
    const chartRows: CacheRow[] = buckets.map((bucket) => ({
      key: bucket.key,
      label: bucket.label,
      tooltipLabel: bucket.tooltipLabel,
      cached: 0,
      uncached: 0,
    }));

    for (const point of series) {
      const bucketIndex = timeBucketIndex(point.bucket_start, buckets);
      if (bucketIndex === null) continue;
      chartRows[bucketIndex].cached += point.provider_cache_read_tokens;
      chartRows[bucketIndex].uncached +=
        point.provider_input_tokens + point.provider_cache_write_tokens;
    }

    return {
      rows: chartRows,
      tickInterval: chartTickInterval(chartRows.length),
    };
  }, [series, timeRange]);

  const cacheReadTokens = summary.provider_cache_read_tokens;
  const predictedWarmRequests = summary.predicted_warm_requests;
  const predictedWarmWithoutRead =
    summary.predicted_warm_without_cache_read;

  return (
    <div>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-start gap-3">
          <DatabaseZap className="mt-0.5 size-4 text-cyan-300" />
          <div>
            <h2 className="inline-flex items-center gap-1.5 text-base font-medium text-balance">
              Prompt Token Caching
              <HelpTooltip label="About Prompt Token Caching">
                Cached and uncached input tokens reported by downstream providers.
              </HelpTooltip>
            </h2>
          </div>
        </div>
        <div className="flex items-center gap-3 text-xs text-muted-foreground">
          <LegendItem color="hsl(var(--muted-foreground))" label="Uncached" />
          <LegendItem color="hsl(var(--brand))" label="Cached" />
        </div>
      </div>

      <div
        className="mt-4 h-52 min-w-0 select-none"
        onMouseDown={(event) => event.preventDefault()}
      >
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={rows} margin={{ top: 8, right: 4, bottom: 0, left: -12 }}>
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
              width={52}
              tickCount={5}
              tickFormatter={formatNumber}
              tick={{ fill: "hsl(var(--faint))", fontSize: 11 }}
              tickLine={false}
              axisLine={false}
            />
            <Tooltip
              cursor={{ fill: "hsl(var(--foreground) / 0.05)" }}
              content={<CacheTooltip hoveredSegment={hoveredSegment} />}
            />
            <Bar
              dataKey="uncached"
              name="Uncached"
              stackId="cache"
              fill="hsl(var(--muted-foreground))"
              isAnimationActive={false}
              onMouseEnter={() => setHoveredSegment("uncached")}
              onMouseLeave={() => setHoveredSegment(null)}
            />
            <Bar
              dataKey="cached"
              name="Cached"
              stackId="cache"
              fill="hsl(var(--brand))"
              isAnimationActive={false}
              onMouseEnter={() => setHoveredSegment("cached")}
              onMouseLeave={() => setHoveredSegment(null)}
            />
          </BarChart>
        </ResponsiveContainer>
      </div>

      <dl className="mt-4 grid gap-3 border-t border-border pt-3 text-xs sm:grid-cols-3">
        <CacheMetric
          label="Cached Input Tokens"
          value={formatNumber(cacheReadTokens)}
        />
        <CacheMetric
          label="Dari-Predicted Warm Requests"
          value={formatNumber(predictedWarmRequests)}
        />
        <CacheMetric
          label="Predicted Warm, No Cache Read"
          value={formatNumber(predictedWarmWithoutRead)}
        />
      </dl>
    </div>
  );
}

function CacheTooltip({
  active,
  label,
  payload,
  hoveredSegment,
}: {
  active?: boolean;
  label?: string;
  payload?: Array<{
    color?: string;
    dataKey?: string | number;
    name?: string;
    payload?: CacheRow;
    value?: number | string;
  }>;
  hoveredSegment: "cached" | "uncached" | null;
}) {
  const visible = (payload?.filter((item) => Number(item.value) > 0) ?? [])
    .slice()
    .sort(
      (left, right) =>
        cacheTooltipOrder(left.dataKey) - cacheTooltipOrder(right.dataKey),
    );
  if (!active || visible.length === 0) return null;
  return (
    <div className="min-w-48 rounded-lg border border-border bg-popover p-3 text-xs shadow-lg shadow-black/40">
      <div className="mb-2 font-medium text-foreground">
        {payload?.[0]?.payload?.tooltipLabel ?? label}
      </div>
      <div className="space-y-1.5">
        {visible.map((item) => {
          const segment = String(item.dataKey);
          const isHovered = segment === hoveredSegment;
          return (
            <div
              key={item.name}
              className="flex items-center justify-between gap-5"
            >
              <span
                className={cn(
                  "flex items-center gap-2 text-muted-foreground",
                  isHovered &&
                    (segment === "cached" ? "text-brand" : "text-foreground"),
                )}
              >
                <span
                  className="size-2 shrink-0"
                  style={{ backgroundColor: item.color }}
                />
                {item.name}
              </span>
              <span className="tabular-nums text-foreground">
                {formatNumber(Number(item.value))}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function cacheTooltipOrder(value: string | number | undefined): number {
  return String(value) === "cached" ? 0 : 1;
}

function LegendItem({ color, label }: { color: string; label: string }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <span className="size-2" style={{ backgroundColor: color }} />
      {label}
    </span>
  );
}

function CacheMetric({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0">
      <dt className="truncate text-xs text-muted-foreground">{label}</dt>
      <dd className="mt-1 tabular-nums text-foreground">{value}</dd>
    </div>
  );
}
