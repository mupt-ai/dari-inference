import { useMemo } from "react";
import {
  Area,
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
  RoutingToolSkillSeriesPoint,
} from "@/lib/routingToolSkills";
import { SearchableMultiSelect } from "@/routes/observability/SearchableMultiSelect";
import {
  formatNumber,
  formatSkillActivityCounts,
} from "@/routes/observability/activityMetrics";
import {
  ALL_SKILLS_SERIES_ID,
  buildSkillActivityTrendRows,
  type SkillComparisonSeries,
} from "@/routes/observability/toolSkillTrendData";
import { chartTickInterval } from "@/routes/observability/timeSeries";
import type { TimeRange } from "@/routes/observability/types";

const INDIVIDUAL_SERIES_COLORS = [
  "var(--chart-green)",
  "var(--chart-blue)",
  "var(--chart-orange)",
  "var(--chart-violet)",
  "var(--chart-red)",
  "var(--chart-rose)",
  "var(--chart-lime)",
  "var(--chart-indigo)",
  "color-mix(in srgb, var(--chart-green) 68%, hsl(var(--foreground)))",
  "color-mix(in srgb, var(--chart-blue) 68%, hsl(var(--foreground)))",
];

type SkillTrendSeries = SkillComparisonSeries & {
  name: string;
  color: string;
};

type SkillTrendRow = Record<string, string | number> & {
  key: string;
  label: string;
  tooltipLabel: string;
  all_skill_uses: number;
  all_skill_file_reads: number;
};

export function SkillActivityComparisonChart({
  aggregatePoints,
  points,
  items,
  selectedIds,
  timeRange,
  loading,
  onSelectedIdsChange,
}: {
  aggregatePoints: RoutingToolSkillAggregateSeriesPoint[];
  points: RoutingToolSkillSeriesPoint[];
  items: RoutingToolSkillItem[];
  selectedIds: string[];
  timeRange: TimeRange;
  loading: boolean;
  onSelectedIdsChange: (ids: string[]) => void;
}) {
  const includeAggregate = selectedIds.includes(ALL_SKILLS_SERIES_ID);
  const individualIds = useMemo(
    () => selectedIds.filter((id) => id !== ALL_SKILLS_SERIES_ID),
    [selectedIds],
  );
  const { rows, individualSeries, hasActivity } = useMemo(
    () =>
      buildSkillActivityTrendRows(
        aggregatePoints,
        points,
        individualIds,
        includeAggregate,
        timeRange,
      ),
    [aggregatePoints, includeAggregate, individualIds, points, timeRange],
  );
  const names = useMemo(() => {
    const result = new Map(
      items.map((item) => [item.capability_id, item.observed_name]),
    );
    for (const point of points) {
      if (!result.has(point.capability_id)) {
        result.set(point.capability_id, point.observed_name);
      }
    }
    return result;
  }, [items, points]);
  const series: SkillTrendSeries[] = individualSeries.map(
    (definition, index) => ({
      ...definition,
      name: names.get(definition.id) ?? definition.id,
      color:
        INDIVIDUAL_SERIES_COLORS[
          index % INDIVIDUAL_SERIES_COLORS.length
        ],
    }),
  );
  const tickInterval = chartTickInterval(rows.length);

  if (loading) return <Skeleton className="h-72 w-full" />;

  const toggleSeries = (id: string) => {
    if (selectedIds.includes(id)) {
      onSelectedIdsChange(selectedIds.filter((candidate) => candidate !== id));
      return;
    }
    if (id === ALL_SKILLS_SERIES_ID) {
      onSelectedIdsChange([ALL_SKILLS_SERIES_ID, ...selectedIds]);
      return;
    }
    if (individualIds.length < 10) {
      onSelectedIdsChange([...selectedIds, id]);
    }
  };

  return (
    <div className="min-w-0">
      <div
        className="relative h-64 min-w-0 select-none"
        role="img"
        aria-label="Skill Activity over the selected date range"
        onMouseDown={(event) => event.preventDefault()}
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
              cursor={{ stroke: "hsl(var(--muted-foreground) / 0.45)" }}
              content={
                <SkillActivityTooltip
                  includeAggregate={includeAggregate}
                  series={series}
                />
              }
            />
            {includeAggregate ? (
              <>
                <Area
                  type="monotone"
                  dataKey="all_skill_file_reads"
                  stackId="all-skills"
                  stroke="var(--chart-cyan)"
                  fill="var(--chart-cyan)"
                  fillOpacity={0.28}
                  strokeWidth={1.5}
                  dot={false}
                  activeDot={{ r: 3 }}
                  isAnimationActive={false}
                />
                <Area
                  type="monotone"
                  dataKey="all_skill_uses"
                  stackId="all-skills"
                  stroke="var(--chart-amber)"
                  fill="var(--chart-amber)"
                  fillOpacity={0.28}
                  strokeWidth={1.5}
                  dot={false}
                  activeDot={{ r: 3 }}
                  isAnimationActive={false}
                />
              </>
            ) : null}
            {series.map((item) => (
              <Line
                key={item.id}
                type="monotone"
                dataKey={item.key}
                name={item.name}
                stroke={item.color}
                strokeWidth={2}
                dot={false}
                activeDot={{ r: 3 }}
                isAnimationActive={false}
              />
            ))}
          </ComposedChart>
        </ResponsiveContainer>
        {!hasActivity ? (
          <div className="pointer-events-none absolute bottom-[30px] left-[42px] right-2 top-2 flex items-center justify-center px-2 text-center">
            <span className="max-w-full border border-border bg-card/90 px-3 py-2 text-xs text-muted-foreground">
              No Skill Activity in This Date Range
            </span>
          </div>
        ) : null}
      </div>

      <div className="mt-3 flex flex-col gap-3 border-t border-border pt-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-4 gap-y-2 text-[10px] text-muted-foreground">
          {includeAggregate ? (
            <LegendButton
              label="All"
              onClick={() => toggleSeries(ALL_SKILLS_SERIES_ID)}
              splitColor
            />
          ) : null}
          {series.map((item) => (
            <LegendButton
              key={item.id}
              label={item.name}
              color={item.color}
              onClick={() => toggleSeries(item.id)}
            />
          ))}
          {!includeAggregate && series.length === 0 ? (
            <span>No Series Selected</span>
          ) : null}
        </div>
        <SearchableMultiSelect
          value={selectedIds}
          options={[
            {
              value: ALL_SKILLS_SERIES_ID,
              label: "All",
              detail: "Aggregate Across All Skills",
              countsTowardLimit: false,
            },
            ...items.map((item) => ({
              value: item.capability_id,
              label: item.observed_name,
              detail: formatSkillActivityCounts(item.uses, item.file_reads),
            })),
          ]}
          onChange={onSelectedIdsChange}
          title="Choose Skill Series"
          description="Compare all activity with up to 10 individual skills."
          allLabel="All Skills"
          countLabel="Series"
          ariaLabel="Choose skill chart series"
          className="h-8 w-full sm:w-40"
          maxSelections={10}
        />
      </div>
    </div>
  );
}

function LegendButton({
  label,
  color,
  splitColor = false,
  onClick,
}: {
  label: string;
  color?: string;
  splitColor?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      aria-pressed="true"
      onClick={onClick}
      className="inline-flex min-w-0 items-center gap-1.5 px-0.5 py-0.5 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
    >
      <span
        className="inline-flex size-3 shrink-0 overflow-hidden border border-border p-[2px]"
        aria-hidden="true"
      >
        {splitColor ? (
          <span className="grid size-full grid-cols-2">
            <span className="bg-[var(--chart-cyan)]" />
            <span className="bg-[var(--chart-amber)]" />
          </span>
        ) : (
          <span className="block size-full" style={{ backgroundColor: color }} />
        )}
      </span>
      <span className="max-w-48 truncate" title={label}>
        {label}
      </span>
    </button>
  );
}

function SkillActivityTooltip({
  active,
  payload,
  includeAggregate,
  series,
}: {
  active?: boolean;
  payload?: Array<{ payload?: SkillTrendRow }>;
  includeAggregate: boolean;
  series: SkillTrendSeries[];
}) {
  const row = payload?.[0]?.payload;
  if (!active || !row) return null;
  const entries = series
    .map((item) => ({
      id: item.id,
      name: item.name,
      color: item.color,
      uses: Number(row[item.usesKey] ?? 0),
      fileReads: Number(row[item.fileReadsKey] ?? 0),
    }))
    .filter((item) => item.uses + item.fileReads > 0);
  const allUses = Number(row.all_skill_uses ?? 0);
  const allFileReads = Number(row.all_skill_file_reads ?? 0);
  if (!includeAggregate && entries.length === 0) return null;
  if (includeAggregate && allUses + allFileReads === 0 && entries.length === 0) {
    return null;
  }

  return (
    <div className="min-w-56 border border-border bg-popover p-3 text-xs shadow-lg">
      <div className="font-medium text-foreground">{row.tooltipLabel}</div>
      <div className="mt-2 space-y-2">
        {includeAggregate && allUses + allFileReads > 0 ? (
          <TooltipEntry
            name="All"
            uses={allUses}
            fileReads={allFileReads}
            splitColor
          />
        ) : null}
        {entries.map((item) => (
          <TooltipEntry key={item.id} {...item} />
        ))}
      </div>
    </div>
  );
}

function TooltipEntry({
  name,
  uses,
  fileReads,
  color,
  splitColor = false,
}: {
  name: string;
  uses: number;
  fileReads: number;
  color?: string;
  splitColor?: boolean;
}) {
  return (
    <div className="grid grid-cols-[auto_minmax(0,1fr)_auto] items-start gap-x-2">
      <span
        className="mt-0.5 grid size-2 shrink-0 grid-cols-2 overflow-hidden"
        style={splitColor ? undefined : { backgroundColor: color }}
        aria-hidden="true"
      >
        {splitColor ? (
          <>
            <span className="bg-[var(--chart-cyan)]" />
            <span className="bg-[var(--chart-amber)]" />
          </>
        ) : null}
      </span>
      <span className="max-w-48 truncate text-muted-foreground">{name}</span>
      <span className="tabular-nums text-foreground">
        {formatNumber(uses + fileReads)}
      </span>
      <span className="col-start-2 col-end-4 mt-0.5 text-[10px] text-muted-foreground">
        {formatSkillActivityCounts(uses, fileReads, true)}
      </span>
    </div>
  );
}
