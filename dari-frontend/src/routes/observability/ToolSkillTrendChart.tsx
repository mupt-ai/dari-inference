import { useMemo, useState } from "react";
import {
  Area,
  Bar,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { Skeleton } from "@/components/ui/skeleton";
import type {
  RoutingToolSkillAggregateSeriesPoint,
  RoutingToolSkillItem,
  RoutingToolSkillMode,
  RoutingToolSkillSeriesPoint,
} from "@/lib/routingToolSkills";
import { cn } from "@/lib/utils";
import { SearchableMultiSelect } from "@/routes/observability/SearchableMultiSelect";
import {
  formatNumber,
  formatSkillActivityCounts,
} from "@/routes/observability/activityMetrics";
import { chartTickInterval } from "@/routes/observability/timeSeries";
import {
  ALL_TOOL_SKILL_SERIES_ID,
  buildStackedSkillTrendRows,
  buildToolSkillCompositionTrendRows,
  buildToolSkillComparisonTrendRows,
  OTHER_TOOL_SKILL_SERIES_ID,
  type ToolSkillComparisonTrendRow,
  type ToolSkillTrendMetric,
} from "@/routes/observability/toolSkillTrendData";
import type { TimeRange } from "@/routes/observability/types";

export type { ToolSkillTrendMetric };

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

const COMPARISON_SERIES_COLORS = [
  "var(--chart-green)",
  "var(--chart-blue)",
  "var(--chart-orange)",
  "var(--chart-violet)",
  "var(--chart-red)",
  "var(--chart-cyan)",
  "hsl(326 62% 64%)",
  "hsl(83 52% 53%)",
  "hsl(242 60% 70%)",
  "color-mix(in srgb, var(--chart-blue) 68%, hsl(var(--foreground)))",
];
const OTHER_SERIES_COLOR = "hsl(var(--muted-foreground))";

type TrendSeries = {
  id: string;
  key: string;
  name: string;
  tooltipName?: string;
  color: string;
  isAggregate?: boolean;
};

const STACKED_SKILL_SERIES: TrendSeries[] = [
  {
    id: "file_reads",
    key: "skill_file_reads",
    name: "Skill File Reads",
    tooltipName: "File Reads",
    color: "var(--chart-cyan)",
  },
  {
    id: "uses",
    key: "skill_uses",
    name: "Skill Uses",
    tooltipName: "Uses",
    color: "var(--chart-amber)",
  },
];

export function ToolSkillTrendChart({
  mode,
  metric = "uses",
  aggregatePoints,
  points,
  items,
  compositionIds = [],
  selectedIds,
  timeRange,
  loading = false,
  compact = false,
  stackSkillActivity = false,
  onSelectedIdsChange,
}: {
  mode: RoutingToolSkillMode;
  metric?: ToolSkillTrendMetric;
  aggregatePoints?: RoutingToolSkillAggregateSeriesPoint[];
  points: RoutingToolSkillSeriesPoint[];
  items: RoutingToolSkillItem[];
  compositionIds?: string[];
  selectedIds: string[];
  timeRange: TimeRange;
  loading?: boolean;
  compact?: boolean;
  stackSkillActivity?: boolean;
  onSelectedIdsChange?: (ids: string[]) => void;
}) {
  const [hoveredSeriesId, setHoveredSeriesId] = useState<string | null>(null);
  const [hiddenCompositionIds, setHiddenCompositionIds] = useState<string[]>(
    [],
  );
  const showStackedSkillActivity = mode === "skills" && stackSkillActivity;
  const supportsAggregateSelection =
    mode === "tools" && aggregatePoints !== undefined;
  const includeAggregate =
    supportsAggregateSelection &&
    selectedIds.includes(ALL_TOOL_SKILL_SERIES_ID);
  const individualIds = useMemo(
    () =>
      selectedIds.filter(
        (id) => !supportsAggregateSelection || id !== ALL_TOOL_SKILL_SERIES_ID,
      ),
    [selectedIds, supportsAggregateSelection],
  );
  const showAggregateComposition =
    supportsAggregateSelection && includeAggregate && individualIds.length === 0;
  const resolvedCompositionIds = useMemo(
    () =>
      compositionIds.length > 0
        ? compositionIds
        : Array.from(new Set(points.map((point) => point.capability_id))),
    [compositionIds, points],
  );
  const visibleCompositionIds = useMemo(
    () =>
      resolvedCompositionIds.filter(
        (id) => !hiddenCompositionIds.includes(id),
      ),
    [hiddenCompositionIds, resolvedCompositionIds],
  );
  const itemNames = useMemo(() => {
    const names = new Map(
      items.map((item) => [item.capability_id, item.observed_name]),
    );
    for (const point of points) {
      if (!names.has(point.capability_id)) {
        names.set(point.capability_id, point.observed_name);
      }
    }
    return names;
  }, [items, points]);
  const { rows, series, hasActivity } = useMemo(() => {
    if (showStackedSkillActivity) {
      const stackedTrend = buildStackedSkillTrendRows(
        points,
        individualIds,
        timeRange,
      );
      return {
        rows: stackedTrend.rows,
        series: STACKED_SKILL_SERIES,
        hasActivity: stackedTrend.totalOccurrences > 0,
      };
    }

    if (showAggregateComposition) {
      const trend = buildToolSkillCompositionTrendRows(
        aggregatePoints ?? [],
        points,
        visibleCompositionIds,
        timeRange,
      );
      return {
        rows: trend.rows,
        hasActivity: trend.hasActivity,
        series: [
          {
            id: ALL_TOOL_SKILL_SERIES_ID,
            key: "all_skill_uses",
            name: "All",
            color: "var(--chart-amber)",
            isAggregate: true,
          },
          ...trend.compositionSeries.map(
            (definition, index): TrendSeries => {
              const compositionIndex = resolvedCompositionIds.indexOf(
                definition.id,
              );
              const colorIndex =
                compositionIndex >= 0 ? compositionIndex : index;
              return {
                id: definition.id,
                key: definition.usesKey,
                name:
                  definition.id === OTHER_TOOL_SKILL_SERIES_ID
                    ? "Other"
                    : (itemNames.get(definition.id) ?? definition.id),
                color:
                  definition.id === OTHER_TOOL_SKILL_SERIES_ID
                    ? OTHER_SERIES_COLOR
                    : COMPARISON_SERIES_COLORS[
                        colorIndex % COMPARISON_SERIES_COLORS.length
                      ],
              };
            },
          ),
        ],
      };
    }

    const trend = buildToolSkillComparisonTrendRows(
      aggregatePoints ?? [],
      points,
      individualIds,
      includeAggregate,
      timeRange,
      metric,
    );
    const individualColors = includeAggregate
      ? COMPARISON_SERIES_COLORS
      : SERIES_COLORS;
    let individualIndex = 0;
    return {
      ...trend,
      series: trend.series.map((definition): TrendSeries => {
        if (definition.isAggregate) {
          return {
            ...definition,
            name: "All",
            color: "var(--chart-amber)",
          };
        }
        const color =
          individualColors[individualIndex % individualColors.length];
        individualIndex += 1;
        return {
          ...definition,
          name: itemNames.get(definition.id) ?? definition.id,
          color,
        };
      }),
    };
  }, [
    aggregatePoints,
    includeAggregate,
    individualIds,
    itemNames,
    metric,
    points,
    resolvedCompositionIds,
    showAggregateComposition,
    showStackedSkillActivity,
    timeRange,
    visibleCompositionIds,
  ]);
  const tickInterval = chartTickInterval(rows.length);
  const noun =
    mode === "tools"
      ? "Tool Calls"
      : showStackedSkillActivity
        ? "Skill Activity"
        : metric === "uses"
          ? "Skill Uses"
          : "Skill File Reads";
  const legendSeries = showStackedSkillActivity
    ? [...series].reverse()
    : series;
  const showComparisonLines = !showStackedSkillActivity && series.length > 1;
  const aggregateDefinition = series.find((item) => item.isAggregate);
  const plottedSeries = series.filter((item) => !item.isAggregate);
  const compositionLegendSeries = resolvedCompositionIds.map((id, index) => ({
    id,
    name: itemNames.get(id) ?? id,
    color:
      COMPARISON_SERIES_COLORS[index % COMPARISON_SERIES_COLORS.length],
  }));
  const otherDefinition = plottedSeries.find(
    (item) => item.id === OTHER_TOOL_SKILL_SERIES_ID,
  );

  if (loading) {
    return <Skeleton className={compact ? "h-52 w-full" : "h-72 w-full"} />;
  }

  const toggleSeries = (id: string) => {
    if (!onSelectedIdsChange) return;
    if (selectedIds.includes(id)) {
      onSelectedIdsChange(
        selectedIds.filter((candidate) => candidate !== id),
      );
      return;
    }
    if (id === ALL_TOOL_SKILL_SERIES_ID) {
      onSelectedIdsChange([ALL_TOOL_SKILL_SERIES_ID, ...selectedIds]);
      return;
    }
    if (individualIds.length < 10) {
      onSelectedIdsChange([...selectedIds, id]);
    }
  };
  const toggleCompositionVisibility = (id: string) => {
    setHiddenCompositionIds((current) =>
      current.includes(id)
        ? current.filter((candidate) => candidate !== id)
        : [...current, id],
    );
  };

  return (
    <div className="min-w-0">
      <div
        className={cn(
          "relative min-w-0 select-none",
          compact ? "h-52" : "h-64",
        )}
        role="img"
        aria-label={`${noun} over the selected date range`}
        onMouseDown={(event) => event.preventDefault()}
        onMouseLeave={() => setHoveredSeriesId(null)}
      >
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart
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
              cursor={
                showAggregateComposition
                  ? { fill: "hsl(var(--muted) / 0.25)" }
                  : { stroke: "hsl(var(--muted-foreground) / 0.45)" }
              }
              content={
                <TrendTooltip
                  series={series}
                  preserveSeriesOrder={showAggregateComposition}
                  reverseSeriesOrder={showStackedSkillActivity}
                  hoveredSeriesId={hoveredSeriesId}
                />
              }
            />
            {aggregateDefinition && !showAggregateComposition ? (
              <Area
                type="monotone"
                dataKey={aggregateDefinition.key}
                stroke="none"
                fill={aggregateDefinition.color}
                fillOpacity={0.12}
                dot={false}
                activeDot={false}
                isAnimationActive={false}
                legendType="none"
                tooltipType="none"
              />
            ) : null}
            {(showAggregateComposition
              ? [...plottedSeries].reverse()
              : plottedSeries
            ).map((item) =>
              showAggregateComposition ? (
                <Bar
                  key={item.id}
                  dataKey={item.key}
                  name={item.name}
                  stackId="all-tool-composition"
                  fill={item.color}
                  maxBarSize={64}
                  activeBar={false}
                  isAnimationActive={false}
                  onMouseEnter={() => setHoveredSeriesId(item.id)}
                  onMouseLeave={() => setHoveredSeriesId(null)}
                />
              ) : showStackedSkillActivity || !showComparisonLines ? (
                <Area
                  key={item.id}
                  type="monotone"
                  dataKey={item.key}
                  name={item.name}
                  stackId={showStackedSkillActivity ? "usage" : undefined}
                  stroke={item.color}
                  fill={item.color}
                  fillOpacity={0.36}
                  strokeWidth={1.5}
                  dot={false}
                  activeDot={{ r: 3 }}
                  isAnimationActive={false}
                  onMouseEnter={
                    showStackedSkillActivity
                      ? () => setHoveredSeriesId(item.id)
                      : undefined
                  }
                  onMouseLeave={
                    showStackedSkillActivity
                      ? () => setHoveredSeriesId(null)
                      : undefined
                  }
                />
              ) : (
                <Line
                  key={item.id}
                  type="monotone"
                  dataKey={item.key}
                  name={item.name}
                  stroke={item.color}
                  strokeWidth={2}
                  dot={false}
                  activeDot={{
                    r: 3,
                    onMouseEnter: () => setHoveredSeriesId(item.id),
                    onMouseLeave: () => setHoveredSeriesId(null),
                  }}
                  isAnimationActive={false}
                  onMouseEnter={() => setHoveredSeriesId(item.id)}
                  onMouseLeave={() => setHoveredSeriesId(null)}
                />
              ),
            )}
            {aggregateDefinition && !showAggregateComposition ? (
              <Line
                type="monotone"
                dataKey={aggregateDefinition.key}
                stroke={aggregateDefinition.color}
                strokeWidth={2.75}
                dot={false}
                activeDot={{
                  r: 3,
                  onMouseEnter: () =>
                    setHoveredSeriesId(aggregateDefinition.id),
                  onMouseLeave: () => setHoveredSeriesId(null),
                }}
                isAnimationActive={false}
                onMouseEnter={() =>
                  setHoveredSeriesId(aggregateDefinition.id)
                }
                onMouseLeave={() => setHoveredSeriesId(null)}
              />
            ) : null}
          </ComposedChart>
        </ResponsiveContainer>
        {!hasActivity ? (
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
            {showAggregateComposition ? (
              <>
                {aggregateDefinition ? (
                  <TrendLegendButton
                    item={aggregateDefinition}
                    onClick={() => toggleSeries(aggregateDefinition.id)}
                  />
                ) : null}
                {compositionLegendSeries.map((item) => (
                  <TrendLegendButton
                    key={item.id}
                    item={item}
                    pressed={!hiddenCompositionIds.includes(item.id)}
                    onClick={() => toggleCompositionVisibility(item.id)}
                  />
                ))}
                {otherDefinition ? (
                  <TrendLegendItem item={otherDefinition} />
                ) : null}
              </>
            ) : (
              (showStackedSkillActivity ? legendSeries : series).map((item) =>
                showStackedSkillActivity ||
                item.id === OTHER_TOOL_SKILL_SERIES_ID ? (
                  <TrendLegendItem key={item.id} item={item} />
                ) : (
                  <TrendLegendButton
                    key={item.id}
                    item={item}
                    onClick={() => toggleSeries(item.id)}
                  />
                ),
              )
            )}
            {!showStackedSkillActivity && series.length === 0 ? (
              <span>No Series Selected</span>
            ) : null}
          </div>
          <SearchableMultiSelect
            value={selectedIds}
            options={[
              ...(supportsAggregateSelection
                ? [
                    {
                      value: ALL_TOOL_SKILL_SERIES_ID,
                      label: "All",
                      detail: "Aggregate Across All Tools",
                      countsTowardLimit: false,
                    },
                  ]
                : []),
              ...items.map((item) => ({
                value: item.capability_id,
                label: item.observed_name,
                detail: showStackedSkillActivity
                  ? formatSkillActivityCounts(item.uses, item.file_reads)
                  : `${formatNumber(
                      metric === "uses" ? item.uses : item.file_reads,
                    )} ${mode === "tools" ? "Calls" : metric === "uses" ? "Uses" : "File Reads"}`,
              })),
            ]}
            onChange={onSelectedIdsChange}
            title={`Choose ${mode === "tools" ? "Tool" : "Skill"} Series`}
            description={
              supportsAggregateSelection
                ? "Compare all calls with up to 10 individual tools."
                : `Select up to 10 series to compare. The five ${mode === "tools" ? "most-used tools" : "most-active skills"} are selected by default.`
            }
            allLabel={mode === "tools" ? "All Tools" : "All Series"}
            countLabel="Series"
            ariaLabel={`Choose ${mode === "tools" ? "tool" : "skill"} chart series`}
            className="h-8 w-full sm:w-40"
            maxSelections={10}
          />
        </div>
      ) : (!compact || showStackedSkillActivity) && series.length ? (
        <div className="mt-3 flex flex-wrap items-center justify-center gap-x-4 gap-y-2 text-[10px] text-muted-foreground">
          {legendSeries.map((item) => (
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

function TrendLegendButton({
  item,
  pressed = true,
  onClick,
}: {
  item: Pick<TrendSeries, "id" | "name" | "color">;
  pressed?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      aria-pressed={pressed}
      onClick={onClick}
      className="inline-flex min-w-0 items-center gap-1.5 px-0.5 py-0.5 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
    >
      <span
        className="inline-flex size-3 shrink-0 border border-border p-[2px]"
        aria-hidden="true"
      >
        <span
          className="block size-full"
          style={{ backgroundColor: pressed ? item.color : "transparent" }}
        />
      </span>
      <span className="max-w-48 truncate" title={item.name}>
        {item.name}
      </span>
    </button>
  );
}

function TrendLegendItem({
  item,
}: {
  item: Pick<TrendSeries, "id" | "name" | "color">;
}) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <span
        className="size-2 shrink-0"
        style={{ backgroundColor: item.color }}
        aria-hidden="true"
      />
      <span className="max-w-48 truncate" title={item.name}>
        {item.name}
      </span>
    </span>
  );
}

function TrendTooltip({
  active,
  payload,
  series,
  preserveSeriesOrder = false,
  reverseSeriesOrder = false,
  hoveredSeriesId,
}: {
  active?: boolean;
  payload?: Array<{
    payload?: ToolSkillComparisonTrendRow;
  }>;
  series: TrendSeries[];
  preserveSeriesOrder?: boolean;
  reverseSeriesOrder?: boolean;
  hoveredSeriesId: string | null;
}) {
  const seriesOrder = new Map(series.map((item, index) => [item.id, index]));
  const row = payload?.[0]?.payload;
  const values = series
    .map((item) => ({ ...item, value: Number(row?.[item.key] ?? 0) }))
    .filter((item) => item.value > 0)
    .sort((left, right) => {
      const leftIndex = seriesOrder.get(left.id) ?? 0;
      const rightIndex = seriesOrder.get(right.id) ?? 0;
      if (reverseSeriesOrder) return rightIndex - leftIndex;
      if (preserveSeriesOrder) return leftIndex - rightIndex;
      return right.value - left.value;
    });
  if (!active || !row || values.length === 0) return null;

  return (
    <div className="min-w-52 border border-border bg-popover p-3 text-xs shadow-lg">
      <div className="font-medium text-foreground">
        {String(row.tooltipLabel ?? "")}
      </div>
      <div className="mt-2 space-y-1.5">
        {values.map((item) => {
          const highlighted = hoveredSeriesId === item.id;
          return (
            <div
              key={item.id}
              className="flex items-center justify-between gap-5"
            >
              <span className="flex min-w-0 items-center gap-2">
                <span
                  className="size-2 shrink-0"
                  style={{ backgroundColor: item.color }}
                  aria-hidden="true"
                />
                <span
                  className={cn(
                    "max-w-48 truncate text-muted-foreground",
                    highlighted && "font-medium text-brand",
                  )}
                >
                  {item.tooltipName ?? item.name}
                </span>
              </span>
              <span className="shrink-0 tabular-nums text-foreground">
                {formatNumber(item.value)}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}
