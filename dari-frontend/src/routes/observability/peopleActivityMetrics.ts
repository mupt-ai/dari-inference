import type {
  RoutingActivityActivePeoplePoint,
  RoutingActivityPersonSeriesPoint,
} from "@/lib/routingPeopleActivity";
import {
  timeBucketIndex,
  type TimeBucket,
} from "@/routes/observability/timeSeries";

export type ComparisonMetric =
  "messages" | "tokens" | "conversations" | "spend";

export type PeopleChartRow = {
  key: string;
  label: string;
  tooltipLabel: string;
} & Record<string, string | number>;

export function buildActivePeopleRows(
  series: RoutingActivityActivePeoplePoint[],
  buckets: TimeBucket[],
): PeopleChartRow[] {
  const activeByBucket = buckets.map(() => 0);
  for (const point of series) {
    const bucketIndex = timeBucketIndex(point.bucket_start, buckets);
    if (bucketIndex !== null) {
      activeByBucket[bucketIndex] += point.active_people;
    }
  }

  return buckets.map((bucket, index) => ({
    key: bucket.key,
    label: bucket.label,
    tooltipLabel: bucket.tooltipLabel,
    activePeople: activeByBucket[index],
  }));
}

export function buildComparisonRows(
  series: RoutingActivityPersonSeriesPoint[],
  buckets: TimeBucket[],
  selectedPersonIds: string[],
  metric: ComparisonMetric,
): PeopleChartRow[] {
  const selected = new Set(selectedPersonIds);
  const rows: PeopleChartRow[] = buckets.map((bucket) => ({
    key: bucket.key,
    label: bucket.label,
    tooltipLabel: bucket.tooltipLabel,
    ...Object.fromEntries(selectedPersonIds.map((personId) => [personId, 0])),
  }));

  for (const point of series) {
    if (!selected.has(point.user_id)) continue;
    const bucketIndex = timeBucketIndex(point.bucket_start, buckets);
    if (bucketIndex === null) continue;

    const current = Number(rows[bucketIndex][point.user_id]);
    if (metric === "messages") {
      rows[bucketIndex][point.user_id] = current + point.messages_sent;
    } else if (metric === "tokens") {
      rows[bucketIndex][point.user_id] = current + point.provider_total_tokens;
    } else if (metric === "conversations") {
      rows[bucketIndex][point.user_id] = current + point.conversations;
    } else {
      rows[bucketIndex][point.user_id] =
        current + Number(point.provider_spend_usd ?? 0);
    }
  }

  return rows;
}

export function activePeopleTitle(buckets: TimeBucket[]): string {
  const first = buckets[0];
  if (!first) return "Active People";
  const bucketDuration = first.endMs - first.startMs;
  if (bucketDuration >= 25 * 24 * 60 * 60 * 1000) {
    return "Monthly Active People";
  }
  if (bucketDuration >= 6 * 24 * 60 * 60 * 1000) {
    return "Weekly Active People";
  }
  if (bucketDuration >= 20 * 60 * 60 * 1000) {
    return "Daily Active People";
  }
  return "Active People";
}
