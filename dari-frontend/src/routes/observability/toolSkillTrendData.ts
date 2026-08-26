import type { RoutingToolSkillSeriesPoint } from "../../lib/routingToolSkills";
import { buildTimeBuckets, timeBucketIndex } from "./timeSeries";
import type { TimeRange } from "./types";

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
