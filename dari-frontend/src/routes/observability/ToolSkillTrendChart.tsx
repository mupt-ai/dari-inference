import { useMemo } from "react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { Skeleton } from "@/components/ui/skeleton";
import type {
  RoutingToolSkillItem,
  RoutingToolSkillMode,
  RoutingToolSkillSeriesPoint,
} from "@/lib/routingToolSkills";
import { cn } from "@/lib/utils";
import { SearchableMultiSelect } from "@/routes/observability/SearchableMultiSelect";
import { formatNumber } from "@/routes/observability/activityMetrics";
import {
  buildTimeBuckets,
  chartTickInterval,
} from "@/routes/observability/timeSeries";
import type { TimeRange } from "@/routes/observability/types";

const SERIES_COLORS = [
  "var(--chart-amber)",
  "var(--chart-cyan)",
  "var(--chart-green)",
  "var(--chart-blue)",
  "var(--chart-orange)",
  "var(--chart-violet)",
  "var(--chart-red)",
  "hsl(326 62% 64%)",
  "hsl(83 52% 53%)",
  "hsl(242 60% 70%)",
];

type TrendSeries = {
  id: string;
  key: string;
  name: string;
  color: string;
};

type TrendRow = {
  key: string;
  label: string;
  tooltipLabel: string;
  [seriesKey: string]: string | number;
};

export type ToolSkillTrendMetric = "uses" | "file_reads";

export function ToolSkillTrendChart({
  mode,
  metric = "uses",
  points,
  items,
  selectedIds,
  timeRange,
  loading = false,
  compact = false,
  onSelectedIdsChange,
}: {
  mode: RoutingToolSkillMode;
  metric?: ToolSkillTrendMetric;
  points: RoutingToolSkillSeriesPoint[];
  items: RoutingToolSkillItem[];
  selectedIds: string[];
  timeRange: TimeRange;
  loading?: boolean;
  compact?: boolean;
  onSelectedIdsChange?: (ids: string[]) => void;
}) {
  const { rows, series, totalOccurrences } = useMemo(
    () => buildTrend(points, items, selectedIds, timeRange, metric),
    [items, metric, points, selectedIds, timeRange]
  );
  const tickInterval = chartTickInterval(rows.length);
  const noun = mode === "tools"
    ? "Tool Calls"
    : metric === "uses"
      ? "Skill Uses"
      : "Skill File Reads";

  if (loading) {
    return <Skeleton className={compact ? "h-52 w-full" : "h-72 w-full"} />;
  }

  const toggleSeries = (id: string) => {
    if (!onSelectedIdsChange) return;
    onSelectedIdsChange(
      selectedIds.includes(id)
        ? selectedIds.filter((candidate) => candidate !== id)
        : [...selectedIds, id].slice(0, 10)
    );
  };

  return (
    <div className="min-w-0">
      <div
        className={cn(
          "relative min-w-0 select-none",
          compact ? "h-52" : "h-64"
        )}
        role="img"
        aria-label={`${noun} over the selected date range`}
        onMouseDown={(event) => event.preventDefault()}
      >
        <ResponsiveContainer width="100%" height="100%">
          <AreaChart
            data={rows}
            margin={{ top: 8, right: 8, bottom: 0, left: 0 }}
          >
            <CartesianGrid
              stroke="hsl(var(--border))"
              strokeDasharray="3 3"
              vertical
            />
            <XAxis
              dataKey="label"
              interval={tickInterval}
              minTickGap={12}
              padding={{ left: 10, right: 10 }}
              tick={{ fill: "hsl(var(--muted-foreground))", fontSize: 10 }}
              tickLine={false}
              axisLine={{ stroke: "hsl(var(--border))" }}
            />
            <YAxis
              width={42}
              allowDecimals={false}
              tickCount={5}
              tickFormatter={formatNumber}
              tick={{ fill: "hsl(var(--muted-foreground))", fontSize: 10 }}
              tickLine={false}
              axisLine={false}
            />
            <Tooltip
              cursor={{ stroke: "hsl(var(--muted-foreground) / 0.45)" }}
              content={<TrendTooltip series={series} />}
            />
            {series.map((item) => (
              <Area
                key={item.id}
                type="monotone"
                dataKey={item.key}
                name={item.name}
                stackId="usage"
                stroke={item.color}
                fill={item.color}
                fillOpacity={0.42}
                strokeWidth={1.5}
                dot={false}
                activeDot={{ r: 3 }}
                isAnimationActive={false}
              />
            ))}
          </AreaChart>
        </ResponsiveContainer>
        {totalOccurrences === 0 ? (
          <div className="pointer-events-none absolute bottom-[30px] left-[42px] right-2 top-2 flex items-center justify-center px-2 text-center">
            <span className="max-w-full border border-border bg-card/90 px-3 py-2 text-xs text-muted-foreground">
              No {noun} in This Date Range
            </span>
          </div>
        ) : null}
      </div>

      {onSelectedIdsChange ? (
        <div className="mt-3 flex flex-col gap-3 border-t border-border pt-3 sm:flex-row sm:items-start sm:justify-between">
          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-4 gap-y-2 text-[10px] text-muted-foreground">
            {series.map((item) => (
              <button
                key={item.id}
                type="button"
                aria-pressed="true"
                onClick={() => toggleSeries(item.id)}
                className="inline-flex min-w-0 items-center gap-1.5 px-0.5 py-0.5 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                <span
                  className="inline-flex size-3 shrink-0 border p-[2px]"
                  style={{ borderColor: item.color }}
                  aria-hidden="true"
                >
                  <span
                    className="block size-full"
                    style={{ backgroundColor: item.color }}
                  />
                </span>
                <span className="max-w-48 truncate" title={item.name}>
                  {item.name}
                </span>
              </button>
            ))}
            {series.length === 0 ? <span>No Series Selected</span> : null}
          </div>
          <SearchableMultiSelect
            value={selectedIds}
            options={items.map((item) => ({
              value: item.capability_id,
              label: item.observed_name,
              detail: `${formatNumber(
                metric === "uses" ? item.uses : item.file_reads,
              )} ${mode === "tools" ? "Calls" : metric === "uses" ? "Uses" : "File Reads"}`,
            }))}
            onChange={onSelectedIdsChange}
            title={`Choose ${mode === "tools" ? "Tool" : "Skill"} Series`}
            description="Select up to 10 series to compare. The five most-used items are selected by default."
            allLabel="All Series"
            countLabel="Series"
            ariaLabel={`Choose ${mode === "tools" ? "tool" : "skill"} chart series`}
            className="h-8 w-full sm:w-40"
            maxSelections={10}
          />
        </div>
      ) : !compact && series.length ? (
        <div className="mt-3 flex flex-wrap items-center justify-center gap-x-4 gap-y-2 text-[10px] text-muted-foreground">
          {series.map((item) => (
            <span key={item.id} className="inline-flex items-center gap-1.5">
              <span
                className="size-2 shrink-0"
                style={{ backgroundColor: item.color }}
                aria-hidden="true"
              />
              <span className="max-w-52 truncate" title={item.name}>
                {item.name}
              </span>
            </span>
          ))}
        </div>
      ) : null}
    </div>
  );
}

function buildTrend(
  points: RoutingToolSkillSeriesPoint[],
  items: RoutingToolSkillItem[],
  selectedIds: string[],
  timeRange: TimeRange,
  metric: ToolSkillTrendMetric,
): { rows: TrendRow[]; series: TrendSeries[]; totalOccurrences: number } {
  const buckets = buildTimeBuckets(timeRange, "activity");
  const names = new Map(
    items.map((item) => [item.capability_id, item.observed_name])
  );
  for (const point of points) {
    if (!names.has(point.capability_id)) {
      names.set(point.capability_id, point.observed_name);
    }
  }
  const series: TrendSeries[] = selectedIds.map((id, index) => ({
    id,
    key: `series_${index}`,
    name: names.get(id) ?? id,
    color: SERIES_COLORS[index % SERIES_COLORS.length],
  }));
  const seriesById = new Map(series.map((item) => [item.id, item]));
  const rows: TrendRow[] = buckets.map((bucket) => {
    const row: TrendRow = {
      key: bucket.key,
      label: bucket.label,
      tooltipLabel: bucket.tooltipLabel,
    };
    for (const item of series) row[item.key] = 0;
    return row;
  });
  const bucketMs = Math.max(
    60_000,
    buckets[0]?.endMs - buckets[0]?.startMs || 60_000
  );
  let totalOccurrences = 0;
  for (const point of points) {
    const definition = seriesById.get(point.capability_id);
    if (!definition || rows.length === 0) continue;
    const bucketIndex = Math.min(
      rows.length - 1,
      Math.max(
        0,
        Math.floor((Date.parse(point.bucket_start) - timeRange.startMs) / bucketMs)
      )
    );
    rows[bucketIndex][definition.key] =
      Number(rows[bucketIndex][definition.key] ?? 0) + point[metric];
    totalOccurrences += point[metric];
  }
  return { rows, series, totalOccurrences };
}

function TrendTooltip({
  active,
  payload,
  series,
}: {
  active?: boolean;
  payload?: Array<{
    dataKey?: string | number;
    payload?: TrendRow;
    value?: number | string;
  }>;
  series: TrendSeries[];
}) {
  const values = (payload ?? [])
    .map((item) => {
      const definition = series.find(
        (candidate) => candidate.key === String(item.dataKey ?? "")
      );
      return definition
        ? { ...definition, value: Number(item.value ?? 0) }
        : null;
    })
    .filter((item): item is TrendSeries & { value: number } =>
      Boolean(item && item.value > 0)
    )
    .sort((left, right) => right.value - left.value);
  if (!active || values.length === 0) return null;

  return (
    <div className="min-w-52 border border-border bg-popover p-3 text-xs shadow-lg">
      <div className="font-medium text-foreground">
        {String(payload?.[0]?.payload?.tooltipLabel ?? "")}
      </div>
      <div className="mt-2 space-y-1.5">
        {values.map((item) => (
          <div key={item.id} className="flex items-center justify-between gap-5">
            <span className="flex min-w-0 items-center gap-2">
              <span
                className="size-2 shrink-0"
                style={{ backgroundColor: item.color }}
                aria-hidden="true"
              />
              <span className="max-w-48 truncate text-muted-foreground">
                {item.name}
              </span>
            </span>
            <span className="shrink-0 tabular-nums text-foreground">
              {formatNumber(item.value)}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}
