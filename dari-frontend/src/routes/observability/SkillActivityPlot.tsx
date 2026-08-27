import { useState } from "react";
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

import { cn } from "@/lib/utils";
import {
  formatNumber,
  formatSkillActivityCounts,
} from "@/routes/observability/activityMetrics";
import {
  ALL_TOOL_SKILL_SERIES_ID,
  type SkillActivityTrendRow,
  type SkillComparisonSeries,
} from "@/routes/observability/toolSkillTrendData";

export const SKILL_USES_COLOR = "var(--chart-amber)";
export const SKILL_FILE_READS_COLOR = "var(--chart-cyan)";
export const SKILL_ACTIVITY_TOTAL_COLOR = "var(--chart-amber)";

export type SkillActivityMetric = "activity" | "uses" | "file_reads";

export type SkillTrendSeries = SkillComparisonSeries & {
  name: string;
  color: string;
};

export function SkillActivityPlot({
  rows,
  series,
  includeAggregate,
  metric,
  tickInterval,
  yDomainMax,
  compact = false,
  stackBySeries = false,
}: {
  rows: SkillActivityTrendRow[];
  series: SkillTrendSeries[];
  includeAggregate: boolean;
  metric: SkillActivityMetric;
  tickInterval: number;
  yDomainMax?: number;
  compact?: boolean;
  stackBySeries?: boolean;
}) {
  const [hoveredSeriesId, setHoveredSeriesId] = useState<string | null>(null);
  const selectionCount = series.length + (includeAggregate ? 1 : 0);
  const showEvidenceBreakdown =
    !stackBySeries && metric === "activity" && selectionCount === 1;
  const showComparisonLines =
    !stackBySeries && (includeAggregate || series.length > 1);
  const plottedSeries = stackBySeries ? [...series].reverse() : series;
  const hasActivity = rows.some((row) =>
    rowHasActivity(row, series, includeAggregate, metric),
  );
  const noun =
    metric === "uses"
      ? "Skill Uses"
      : metric === "file_reads"
        ? "Skill File Reads"
        : "Skill Activity";

  return (
    <div
      className={cn(
        "relative min-w-0 select-none",
        compact ? "h-56" : "h-64",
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
            domain={yDomainMax === undefined ? undefined : [0, yDomainMax]}
            tick={{ fill: "hsl(var(--muted-foreground))", fontSize: 10 }}
            tickLine={false}
            axisLine={false}
          />
          <Tooltip
            cursor={
              stackBySeries
                ? { fill: "hsl(var(--muted) / 0.25)" }
                : { stroke: "hsl(var(--muted-foreground) / 0.45)" }
            }
            content={
              <SkillActivityTooltip
                includeAggregate={includeAggregate}
                metric={metric}
                series={series}
                showEvidenceBreakdown={showEvidenceBreakdown}
                hoveredSeriesId={hoveredSeriesId}
              />
            }
          />

          {showEvidenceBreakdown && includeAggregate ? (
            <EvidenceAreas
              fileReadsKey="all_skill_file_reads"
              usesKey="all_skill_uses"
              stackId="all-skill-evidence"
              seriesId={ALL_TOOL_SKILL_SERIES_ID}
              emphasizeCumulative
              onHoveredSeriesChange={setHoveredSeriesId}
            />
          ) : null}
          {showEvidenceBreakdown && !includeAggregate && series[0] ? (
            <EvidenceAreas
              fileReadsKey={series[0].fileReadsKey}
              usesKey={series[0].usesKey}
              stackId="selected-skill-evidence"
              seriesId={series[0].id}
              onHoveredSeriesChange={setHoveredSeriesId}
            />
          ) : null}

          {!stackBySeries && !showEvidenceBreakdown && includeAggregate ? (
            <Area
              type="monotone"
              dataKey={aggregateMetricKey(metric)}
              stroke="none"
              fill={metricColor(metric)}
              fillOpacity={0.12}
              dot={false}
              activeDot={false}
              isAnimationActive={false}
              legendType="none"
              tooltipType="none"
            />
          ) : null}

          {!showEvidenceBreakdown
            ? plottedSeries.map((item) => {
                const dataKey = seriesMetricKey(item, metric);
                if (stackBySeries) {
                  return (
                    <ComparisonBar
                      key={item.id}
                      dataKey={dataKey}
                      name={item.name}
                      color={item.color}
                      stackId={`skill-composition-${metric}`}
                      seriesId={item.id}
                      maxBarSize={compact ? 36 : 64}
                      onHoveredSeriesChange={setHoveredSeriesId}
                    />
                  );
                }
                return showComparisonLines ? (
                  <Line
                    key={item.id}
                    type="monotone"
                    dataKey={dataKey}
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
                ) : (
                  <ComparisonArea
                    key={item.id}
                    dataKey={dataKey}
                    name={item.name}
                    color={item.color}
                    seriesId={item.id}
                    onHoveredSeriesChange={setHoveredSeriesId}
                  />
                );
              })
            : null}
          {!stackBySeries && !showEvidenceBreakdown && includeAggregate ? (
            <ComparisonLine
              dataKey={aggregateMetricKey(metric)}
              color={metricColor(metric)}
              seriesId={ALL_TOOL_SKILL_SERIES_ID}
              onHoveredSeriesChange={setHoveredSeriesId}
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
  );
}

function ComparisonBar({
  dataKey,
  name,
  color,
  stackId,
  seriesId,
  maxBarSize,
  onHoveredSeriesChange,
}: {
  dataKey: string;
  name: string;
  color: string;
  stackId: string;
  seriesId: string;
  maxBarSize: number;
  onHoveredSeriesChange: (id: string | null) => void;
}) {
  return (
    <Bar
      dataKey={dataKey}
      name={name}
      stackId={stackId}
      fill={color}
      maxBarSize={maxBarSize}
      activeBar={false}
      isAnimationActive={false}
      onMouseEnter={() => onHoveredSeriesChange(seriesId)}
      onMouseLeave={() => onHoveredSeriesChange(null)}
    />
  );
}

function EvidenceAreas({
  fileReadsKey,
  usesKey,
  stackId,
  seriesId,
  emphasizeCumulative = false,
  onHoveredSeriesChange,
}: {
  fileReadsKey: string;
  usesKey: string;
  stackId: string;
  seriesId: string;
  emphasizeCumulative?: boolean;
  onHoveredSeriesChange: (id: string | null) => void;
}) {
  return (
    <>
      <ComparisonArea
        dataKey={fileReadsKey}
        name="Skill File Reads"
        color={SKILL_FILE_READS_COLOR}
        stackId={stackId}
        seriesId={seriesId}
        onHoveredSeriesChange={onHoveredSeriesChange}
      />
      <ComparisonArea
        dataKey={usesKey}
        name="Skill Uses"
        color={SKILL_USES_COLOR}
        stackId={stackId}
        seriesId={seriesId}
        strokeWidth={emphasizeCumulative ? 2.75 : 1.5}
        onHoveredSeriesChange={onHoveredSeriesChange}
      />
    </>
  );
}

function ComparisonArea({
  dataKey,
  name,
  color,
  stackId,
  fillOpacity = 0.32,
  seriesId,
  strokeWidth = 1.5,
  detectFillHover = false,
  onHoveredSeriesChange,
}: {
  dataKey: string;
  name: string;
  color: string;
  stackId?: string;
  fillOpacity?: number;
  seriesId: string;
  strokeWidth?: number;
  detectFillHover?: boolean;
  onHoveredSeriesChange: (id: string | null) => void;
}) {
  return (
    <Area
      type="monotone"
      dataKey={dataKey}
      name={name}
      stackId={stackId}
      stroke={color}
      fill={color}
      fillOpacity={fillOpacity}
      strokeWidth={strokeWidth}
      dot={false}
      activeDot={{
        r: 3,
        onMouseEnter: () => onHoveredSeriesChange(seriesId),
        onMouseLeave: () => onHoveredSeriesChange(null),
      }}
      isAnimationActive={false}
      onMouseEnter={
        detectFillHover
          ? () => onHoveredSeriesChange(seriesId)
          : undefined
      }
      onMouseLeave={
        detectFillHover ? () => onHoveredSeriesChange(null) : undefined
      }
    />
  );
}

function ComparisonLine({
  dataKey,
  color,
  seriesId,
  onHoveredSeriesChange,
}: {
  dataKey: string;
  color: string;
  seriesId: string;
  onHoveredSeriesChange: (id: string | null) => void;
}) {
  return (
    <Line
      type="monotone"
      dataKey={dataKey}
      stroke={color}
      strokeWidth={2.75}
      dot={false}
      activeDot={{
        r: 3,
        onMouseEnter: () => onHoveredSeriesChange(seriesId),
        onMouseLeave: () => onHoveredSeriesChange(null),
      }}
      isAnimationActive={false}
      onMouseEnter={() => onHoveredSeriesChange(seriesId)}
      onMouseLeave={() => onHoveredSeriesChange(null)}
    />
  );
}

function SkillActivityTooltip({
  active,
  payload,
  includeAggregate,
  metric,
  series,
  showEvidenceBreakdown,
  hoveredSeriesId,
}: {
  active?: boolean;
  payload?: Array<{ payload?: SkillActivityTrendRow }>;
  includeAggregate: boolean;
  metric: SkillActivityMetric;
  series: SkillTrendSeries[];
  showEvidenceBreakdown: boolean;
  hoveredSeriesId: string | null;
}) {
  const row = payload?.[0]?.payload;
  if (!active || !row) return null;

  const entries = series
    .map((item) => {
      const uses = Number(row[item.usesKey] ?? 0);
      const fileReads = Number(row[item.fileReadsKey] ?? 0);
      return {
        id: item.id,
        name: item.name,
        color: item.color,
        uses,
        fileReads,
        value: metricValue(metric, uses, fileReads),
      };
    })
    .filter((item) => item.value > 0);
  const allUses = Number(row.all_skill_uses ?? 0);
  const allFileReads = Number(row.all_skill_file_reads ?? 0);
  const allValue = metricValue(metric, allUses, allFileReads);
  if ((!includeAggregate || allValue === 0) && entries.length === 0) return null;

  return (
    <div className="min-w-52 border border-border bg-popover p-3 text-xs shadow-lg">
      <div className="font-medium text-foreground">{row.tooltipLabel}</div>
      <div className="mt-2 space-y-2">
        {includeAggregate && allValue > 0 ? (
          <TooltipEntry
            name="All"
            value={allValue}
            color={
              metric === "activity"
                ? SKILL_ACTIVITY_TOTAL_COLOR
                : metricColor(metric)
            }
            splitColor={showEvidenceBreakdown}
            detail={
              showEvidenceBreakdown
                ? formatSkillActivityCounts(allUses, allFileReads, true)
                : undefined
            }
            highlighted={hoveredSeriesId === ALL_TOOL_SKILL_SERIES_ID}
          />
        ) : null}
        {entries.map((item) => (
          <TooltipEntry
            key={item.id}
            name={item.name}
            value={item.value}
            color={showEvidenceBreakdown ? undefined : item.color}
            splitColor={showEvidenceBreakdown}
            detail={
              showEvidenceBreakdown
                ? formatSkillActivityCounts(item.uses, item.fileReads, true)
                : undefined
            }
            highlighted={hoveredSeriesId === item.id}
          />
        ))}
      </div>
    </div>
  );
}

function TooltipEntry({
  name,
  value,
  color,
  splitColor = false,
  detail,
  highlighted = false,
}: {
  name: string;
  value: number;
  color?: string;
  splitColor?: boolean;
  detail?: string;
  highlighted?: boolean;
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
      <span
        className={cn(
          "max-w-48 truncate text-muted-foreground",
          highlighted && "font-medium text-brand",
        )}
        title={name}
      >
        {name}
      </span>
      <span className="tabular-nums text-foreground">{formatNumber(value)}</span>
      {detail ? (
        <span className="col-start-2 col-end-4 mt-0.5 text-[10px] text-muted-foreground">
          {detail}
        </span>
      ) : null}
    </div>
  );
}

function aggregateMetricKey(metric: SkillActivityMetric) {
  if (metric === "activity") return "all_skill_activity";
  return metric === "uses" ? "all_skill_uses" : "all_skill_file_reads";
}

function seriesMetricKey(
  series: SkillTrendSeries,
  metric: SkillActivityMetric,
) {
  if (metric === "uses") return series.usesKey;
  if (metric === "file_reads") return series.fileReadsKey;
  return series.key;
}

function metricColor(metric: SkillActivityMetric) {
  if (metric === "activity") return SKILL_ACTIVITY_TOTAL_COLOR;
  return metric === "uses" ? SKILL_USES_COLOR : SKILL_FILE_READS_COLOR;
}

function metricValue(
  metric: SkillActivityMetric,
  uses: number,
  fileReads: number,
) {
  if (metric === "uses") return uses;
  if (metric === "file_reads") return fileReads;
  return uses + fileReads;
}

function rowHasActivity(
  row: SkillActivityTrendRow,
  series: SkillTrendSeries[],
  includeAggregate: boolean,
  metric: SkillActivityMetric,
) {
  const aggregateValue = includeAggregate
    ? metricValue(
        metric,
        Number(row.all_skill_uses ?? 0),
        Number(row.all_skill_file_reads ?? 0),
      )
    : 0;
  if (aggregateValue > 0) return true;
  return series.some(
    (item) =>
      metricValue(
        metric,
        Number(row[item.usesKey] ?? 0),
        Number(row[item.fileReadsKey] ?? 0),
      ) > 0,
  );
}
