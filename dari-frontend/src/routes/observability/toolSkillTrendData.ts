import type {
  RoutingToolSkillAggregateSeriesPoint,
  RoutingToolSkillSeriesPoint,
} from "../../lib/routingToolSkills";
import { buildTimeBuckets, timeBucketIndex } from "./timeSeries";
import type { TimeRange } from "./types";

export const ALL_TOOL_SKILL_SERIES_ID = "$all";
export const OTHER_TOOL_SKILL_SERIES_ID = "$other";

export type ToolSkillTrendMetric = "uses" | "file_reads";

export type ToolSkillComparisonSeries = {
  id: string;
  key: string;
  isAggregate: boolean;
};

export type ToolSkillComparisonTrendRow = Record<string, string | number> & {
  key: string;
  label: string;
  tooltipLabel: string;
};

export type SkillComparisonSeries = {
  id: string;
  key: string;
  usesKey: string;
  fileReadsKey: string;
};

export type SkillActivityTrendRow = Record<string, string | number> & {
  key: string;
  label: string;
  tooltipLabel: string;
  all_skill_activity: number;
  all_skill_uses: number;
  all_skill_file_reads: number;
};

export type SkillActivityEvidenceMetric = "uses" | "file_reads";

export function buildToolSkillComparisonTrendRows(
  aggregatePoints: RoutingToolSkillAggregateSeriesPoint[],
  points: RoutingToolSkillSeriesPoint[],
  capabilityIds: string[],
  includeAggregate: boolean,
  timeRange: TimeRange,
  metric: ToolSkillTrendMetric,
) {
  const individualSeries = capabilityIds.map((id, index) => ({
    id,
    key: `series_${index}`,
    isAggregate: false,
  }));
  const aggregateSeries: ToolSkillComparisonSeries[] = includeAggregate
    ? [
        {
          id: ALL_TOOL_SKILL_SERIES_ID,
          key: "all_tool_skill_activity",
          isAggregate: true,
        },
      ]
    : [];
  const series = [...aggregateSeries, ...individualSeries];
  const seriesById = new Map(
    individualSeries.map((definition) => [definition.id, definition]),
  );
  const buckets = buildTimeBuckets(timeRange, "activity");
  const rows: ToolSkillComparisonTrendRow[] = buckets.map((bucket) => {
    const row: ToolSkillComparisonTrendRow = {
      key: bucket.key,
      label: bucket.label,
      tooltipLabel: bucket.tooltipLabel,
    };
    for (const definition of series) row[definition.key] = 0;
    return row;
  });
  let hasActivity = false;

  if (includeAggregate) {
    const aggregateKey = aggregateSeries[0].key;
    for (const point of aggregatePoints) {
      const bucketIndex = timeBucketIndex(point.bucket_start, buckets);
      if (bucketIndex === null) continue;
      const value = point[metric];
      rows[bucketIndex][aggregateKey] =
        Number(rows[bucketIndex][aggregateKey]) + value;
      hasActivity ||= value > 0;
    }
  }

  for (const point of points) {
    const bucketIndex = timeBucketIndex(point.bucket_start, buckets);
    const definition = seriesById.get(point.capability_id);
    if (!definition || bucketIndex === null) continue;
    const value = point[metric];
    rows[bucketIndex][definition.key] =
      Number(rows[bucketIndex][definition.key]) + value;
    hasActivity ||= value > 0;
  }

  return { rows, series, hasActivity };
}

export function sharedSkillActivityAxisMax(
  rows: SkillActivityTrendRow[],
  series: SkillComparisonSeries[],
  includeAggregate: boolean,
) {
  const maximum = Math.max(
    skillActivityMetricMaximum(rows, series, includeAggregate, "uses"),
    skillActivityMetricMaximum(rows, series, includeAggregate, "file_reads"),
  );
  return maximum > 0 ? Math.ceil(maximum * 1.08) : 1;
}

function skillActivityMetricMaximum(
  rows: SkillActivityTrendRow[],
  series: SkillComparisonSeries[],
  includeAggregate: boolean,
  metric: SkillActivityEvidenceMetric,
) {
  const aggregateKey =
    metric === "uses" ? "all_skill_uses" : "all_skill_file_reads";
  return rows.reduce((maximum, row) => {
    const values = series.map((item) =>
      Number(row[metric === "uses" ? item.usesKey : item.fileReadsKey] ?? 0),
    );
    const individualMaximum = Math.max(0, ...values);
    const aggregateMaximum = includeAggregate
      ? Number(row[aggregateKey] ?? 0)
      : 0;
    return Math.max(maximum, aggregateMaximum, individualMaximum);
  }, 0);
}

export function buildStackedSkillTrendRows(
  points: RoutingToolSkillSeriesPoint[],
  capabilityIds: string[],
  timeRange: TimeRange,
) {
  const selectedIds = new Set(capabilityIds);
  const buckets = buildTimeBuckets(timeRange, "activity");
  const rows = buckets.map((bucket) => ({
    key: bucket.key,
    label: bucket.label,
    tooltipLabel: bucket.tooltipLabel,
    skill_file_reads: 0,
    skill_uses: 0,
  }));
  let totalOccurrences = 0;

  for (const point of points) {
    const bucketIndex = timeBucketIndex(point.bucket_start, buckets);
    if (!selectedIds.has(point.capability_id) || bucketIndex === null) continue;
    rows[bucketIndex].skill_file_reads += point.file_reads;
    rows[bucketIndex].skill_uses += point.uses;
    totalOccurrences += point.file_reads + point.uses;
  }

  return { rows, totalOccurrences };
}

export function buildSkillActivityTrendRows(
  aggregatePoints: RoutingToolSkillAggregateSeriesPoint[],
  points: RoutingToolSkillSeriesPoint[],
  capabilityIds: string[],
  includeAggregate: boolean,
  timeRange: TimeRange,
) {
  const individualSeries = capabilityIds.map((id, index) => ({
    id,
    key: `skill_${index}`,
    usesKey: `skill_${index}_uses`,
    fileReadsKey: `skill_${index}_file_reads`,
  }));
  const seriesById = new Map(individualSeries.map((series) => [series.id, series]));
  const buckets = buildTimeBuckets(timeRange, "activity");
  const rows: SkillActivityTrendRow[] = buckets.map((bucket) => {
    const row: SkillActivityTrendRow = {
      key: bucket.key,
      label: bucket.label,
      tooltipLabel: bucket.tooltipLabel,
      all_skill_activity: 0,
      all_skill_file_reads: 0,
      all_skill_uses: 0,
    };
    for (const series of individualSeries) {
      row[series.key] = 0;
      row[series.usesKey] = 0;
      row[series.fileReadsKey] = 0;
    }
    return row;
  });
  let hasActivity = false;

  if (includeAggregate) {
    for (const point of aggregatePoints) {
      const bucketIndex = timeBucketIndex(point.bucket_start, buckets);
      if (bucketIndex === null) continue;
      rows[bucketIndex].all_skill_file_reads = point.file_reads;
      rows[bucketIndex].all_skill_uses = point.uses;
      rows[bucketIndex].all_skill_activity = point.file_reads + point.uses;
      hasActivity ||= point.file_reads + point.uses > 0;
    }
  }

  for (const point of points) {
    const bucketIndex = timeBucketIndex(point.bucket_start, buckets);
    const series = seriesById.get(point.capability_id);
    if (!series || bucketIndex === null) continue;
    rows[bucketIndex][series.fileReadsKey] =
      Number(rows[bucketIndex][series.fileReadsKey]) + point.file_reads;
    rows[bucketIndex][series.usesKey] =
      Number(rows[bucketIndex][series.usesKey]) + point.uses;
    rows[bucketIndex][series.key] =
      Number(rows[bucketIndex][series.key]) + point.file_reads + point.uses;
    hasActivity ||= point.file_reads + point.uses > 0;
  }

  return { rows, individualSeries, hasActivity };
}

export function buildToolSkillCompositionTrendRows(
  aggregatePoints: RoutingToolSkillAggregateSeriesPoint[],
  points: RoutingToolSkillSeriesPoint[],
  capabilityIds: string[],
  timeRange: TimeRange,
) {
  const trend = buildSkillActivityTrendRows(
    aggregatePoints,
    points,
    capabilityIds,
    true,
    timeRange,
  );
  const otherSeries: SkillComparisonSeries = {
    id: OTHER_TOOL_SKILL_SERIES_ID,
    key: "other_activity",
    usesKey: "other_uses",
    fileReadsKey: "other_file_reads",
  };
  let hasOtherActivity = false;
  const rows = trend.rows.map((row) => {
    const representedUses = trend.individualSeries.reduce(
      (total, series) => total + Number(row[series.usesKey] ?? 0),
      0,
    );
    const representedFileReads = trend.individualSeries.reduce(
      (total, series) => total + Number(row[series.fileReadsKey] ?? 0),
      0,
    );
    const otherUses = Math.max(0, row.all_skill_uses - representedUses);
    const otherFileReads = Math.max(
      0,
      row.all_skill_file_reads - representedFileReads,
    );
    hasOtherActivity ||= otherUses + otherFileReads > 0;
    return {
      ...row,
      [otherSeries.key]: otherUses + otherFileReads,
      [otherSeries.usesKey]: otherUses,
      [otherSeries.fileReadsKey]: otherFileReads,
    };
  });

  return {
    ...trend,
    rows,
    compositionSeries: hasOtherActivity
      ? [...trend.individualSeries, otherSeries]
      : trend.individualSeries,
  };
}
