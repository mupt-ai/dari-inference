import { useMemo, useState } from "react";

import { Skeleton } from "@/components/ui/skeleton";
import type {
  RoutingToolSkillAggregateSeriesPoint,
  RoutingToolSkillItem,
  RoutingToolSkillSeriesPoint,
} from "@/lib/routingToolSkills";
import { SearchableMultiSelect } from "@/routes/observability/SearchableMultiSelect";
import { formatSkillActivityCounts } from "@/routes/observability/activityMetrics";
import {
  SKILL_ACTIVITY_TOTAL_COLOR,
  SKILL_FILE_READS_COLOR,
  SKILL_USES_COLOR,
  SkillActivityPlot,
  type SkillTrendSeries,
} from "@/routes/observability/SkillActivityPlot";
import {
  ALL_TOOL_SKILL_SERIES_ID,
  buildSkillActivityTrendRows,
  buildToolSkillCompositionTrendRows,
  OTHER_TOOL_SKILL_SERIES_ID,
  sharedSkillActivityAxisMax,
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
const OTHER_SERIES_COLOR = "hsl(var(--muted-foreground))";

export type SkillActivityViewMode = "aggregate" | "separate";

export function SkillActivityComparisonChart({
  aggregatePoints,
  points,
  items,
  compositionIds,
  selectedIds,
  timeRange,
  loading,
  viewMode,
  onSelectedIdsChange,
}: {
  aggregatePoints: RoutingToolSkillAggregateSeriesPoint[];
  points: RoutingToolSkillSeriesPoint[];
  items: RoutingToolSkillItem[];
  compositionIds: string[];
  selectedIds: string[];
  timeRange: TimeRange;
  loading: boolean;
  viewMode: SkillActivityViewMode;
  onSelectedIdsChange: (ids: string[]) => void;
}) {
  const [hiddenCompositionIds, setHiddenCompositionIds] = useState<string[]>(
    [],
  );
  const includeAggregate = selectedIds.includes(ALL_TOOL_SKILL_SERIES_ID);
  const individualIds = useMemo(
    () => selectedIds.filter((id) => id !== ALL_TOOL_SKILL_SERIES_ID),
    [selectedIds],
  );
  const showAllComposition = includeAggregate && individualIds.length === 0;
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
  const { rows, individualSeries } = useMemo(
    () => {
      if (showAllComposition) {
        const trend = buildToolSkillCompositionTrendRows(
          aggregatePoints,
          points,
          visibleCompositionIds,
          timeRange,
        );
        return {
          rows: trend.rows,
          individualSeries: trend.compositionSeries,
        };
      }
      return buildSkillActivityTrendRows(
        aggregatePoints,
        points,
        individualIds,
        includeAggregate,
        timeRange,
      );
    },
    [
      aggregatePoints,
      includeAggregate,
      individualIds,
      points,
      showAllComposition,
      timeRange,
      visibleCompositionIds,
    ],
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
    (definition, index) => {
      const compositionIndex = resolvedCompositionIds.indexOf(definition.id);
      const colorIndex =
        showAllComposition && compositionIndex >= 0
          ? compositionIndex
          : index;
      return {
        ...definition,
        name:
          definition.id === OTHER_TOOL_SKILL_SERIES_ID
            ? "Other"
            : (names.get(definition.id) ?? definition.id),
        color:
          definition.id === OTHER_TOOL_SKILL_SERIES_ID
            ? OTHER_SERIES_COLOR
            : INDIVIDUAL_SERIES_COLORS[
                colorIndex % INDIVIDUAL_SERIES_COLORS.length
              ],
      };
    },
  );
  const compositionLegendSeries = resolvedCompositionIds.map((id, index) => ({
    id,
    name: names.get(id) ?? id,
    color: INDIVIDUAL_SERIES_COLORS[index % INDIVIDUAL_SERIES_COLORS.length],
  }));
  const otherSeries = series.find(
    (item) => item.id === OTHER_TOOL_SKILL_SERIES_ID,
  );
  const tickInterval = chartTickInterval(rows.length);
  const separateAxisMax = sharedSkillActivityAxisMax(
    rows,
    series,
    includeAggregate,
  );
  const showEvidenceLegend =
    viewMode === "aggregate" &&
    selectedIds.length === 1 &&
    !includeAggregate;

  if (loading) return <Skeleton className="h-72 w-full" />;

  const toggleSeries = (id: string) => {
    if (selectedIds.includes(id)) {
      onSelectedIdsChange(selectedIds.filter((candidate) => candidate !== id));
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
      {viewMode === "aggregate" ? (
        <SkillActivityPlot
          rows={rows}
          series={series}
          includeAggregate={includeAggregate}
          metric="activity"
          tickInterval={tickInterval}
          stackBySeries={showAllComposition}
        />
      ) : (
        <div className="grid gap-6 lg:grid-cols-2 lg:gap-0 lg:divide-x lg:divide-border">
          <section className="min-w-0 lg:pr-4">
            <h3 className="text-xs font-medium text-balance">Skill Uses</h3>
            <div className="mt-2">
              <SkillActivityPlot
                rows={rows}
                series={series}
                includeAggregate={includeAggregate}
                metric="uses"
                tickInterval={tickInterval}
                yDomainMax={separateAxisMax}
                compact
                stackBySeries={showAllComposition}
              />
            </div>
          </section>
          <section className="min-w-0 lg:pl-4">
            <h3 className="text-xs font-medium text-balance">
              Skill File Reads
            </h3>
            <div className="mt-2">
              <SkillActivityPlot
                rows={rows}
                series={series}
                includeAggregate={includeAggregate}
                metric="file_reads"
                tickInterval={tickInterval}
                yDomainMax={separateAxisMax}
                compact
                stackBySeries={showAllComposition}
              />
            </div>
          </section>
        </div>
      )}

      <div className="mt-3 flex flex-col gap-3 border-t border-border pt-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-4 gap-y-2 text-[10px] text-muted-foreground">
          {showEvidenceLegend ? (
            <>
              <LegendItem label="Skill Uses" color={SKILL_USES_COLOR} />
              <LegendItem
                label="Skill File Reads"
                color={SKILL_FILE_READS_COLOR}
              />
            </>
          ) : showAllComposition ? (
            <>
              <LegendButton
                label="All"
                onClick={() => toggleSeries(ALL_TOOL_SKILL_SERIES_ID)}
                color={
                  viewMode === "aggregate"
                    ? SKILL_ACTIVITY_TOTAL_COLOR
                    : undefined
                }
                splitColor={viewMode === "separate"}
              />
              {compositionLegendSeries.map((item) => (
                <LegendButton
                  key={item.id}
                  label={item.name}
                  color={item.color}
                  pressed={!hiddenCompositionIds.includes(item.id)}
                  onClick={() => toggleCompositionVisibility(item.id)}
                />
              ))}
              {otherSeries ? (
                <LegendItem label={otherSeries.name} color={otherSeries.color} />
              ) : null}
            </>
          ) : (
            <>
              {includeAggregate ? (
                <LegendButton
                  label="All"
                  onClick={() => toggleSeries(ALL_TOOL_SKILL_SERIES_ID)}
                  color={
                    viewMode === "aggregate"
                      ? SKILL_ACTIVITY_TOTAL_COLOR
                      : undefined
                  }
                  splitColor={viewMode === "separate"}
                />
              ) : null}
              {series.map((item) => (
                item.id === OTHER_TOOL_SKILL_SERIES_ID ? (
                  <LegendItem
                    key={item.id}
                    label={item.name}
                    color={item.color}
                  />
                ) : (
                  <LegendButton
                    key={item.id}
                    label={item.name}
                    color={item.color}
                    onClick={() => toggleSeries(item.id)}
                  />
                )
              ))}
              {!includeAggregate && series.length === 0 ? (
                <span>No Series Selected</span>
              ) : null}
            </>
          )}
        </div>
        <SearchableMultiSelect
          value={selectedIds}
          options={[
            {
              value: ALL_TOOL_SKILL_SERIES_ID,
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
  pressed = true,
  onClick,
}: {
  label: string;
  color?: string;
  splitColor?: boolean;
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
        className="inline-flex size-3 shrink-0 overflow-hidden border border-border p-[2px]"
        aria-hidden="true"
      >
        {splitColor ? (
          <span className="grid size-full grid-cols-2">
            <span className="bg-[var(--chart-cyan)]" />
            <span className="bg-[var(--chart-amber)]" />
          </span>
        ) : (
          <span
            className="block size-full"
            style={{ backgroundColor: pressed ? color : "transparent" }}
          />
        )}
      </span>
      <span className="max-w-48 truncate" title={label}>
        {label}
      </span>
    </button>
  );
}

function LegendItem({ label, color }: { label: string; color: string }) {
  return (
    <span className="inline-flex min-w-0 items-center gap-1.5 px-0.5 py-0.5">
      <span
        className="inline-flex size-3 shrink-0 border border-border p-[2px]"
        aria-hidden="true"
      >
        <span className="block size-full" style={{ backgroundColor: color }} />
      </span>
      <span className="max-w-48 truncate" title={label}>
        {label}
      </span>
    </span>
  );
}
