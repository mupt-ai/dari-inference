import type {
  RoutingToolSkillAggregateSeriesPoint,
  RoutingToolSkillSeriesPoint,
} from "../../lib/routingToolSkills";
import { buildTimeBuckets, timeBucketIndex } from "./timeSeries";
import type { TimeRange } from "./types";

export const ALL_SKILLS_SERIES_ID = "$all";

export type SkillComparisonSeries = {
  id: string;
  key: string;
  usesKey: string;
  fileReadsKey: string;
};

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
  const rows = buckets.map((bucket) => {
    const row: Record<string, string | number> = {
      key: bucket.key,
      label: bucket.label,
      tooltipLabel: bucket.tooltipLabel,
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
