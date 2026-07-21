import type { TimeRange } from "@/routes/observability/types";

const MINUTE_MS = 60 * 1000;
const HOUR_MS = 60 * MINUTE_MS;
const DAY_MS = 24 * HOUR_MS;

type TimeSeriesDensity = "activity" | "cache";

export type TimeBucket = {
  key: string;
  startMs: number;
  endMs: number;
  label: string;
  tooltipLabel: string;
};

export function buildTimeBuckets(
  range: TimeRange,
  density: TimeSeriesDensity
): TimeBucket[] {
  const durationMs = Math.max(MINUTE_MS, range.endMs - range.startMs);
  const bucketMs = bucketDuration(durationMs, density);
  const bucketCount = Math.max(1, Math.ceil(durationMs / bucketMs));

  return Array.from({ length: bucketCount }, (_, index) => {
    const startMs = range.startMs + index * bucketMs;
    return {
      key: new Date(startMs).toISOString(),
      startMs,
      endMs: Math.min(range.endMs, startMs + bucketMs),
      label: formatAxisLabel(startMs, durationMs),
      tooltipLabel: formatTooltipLabel(startMs, bucketMs),
    };
  });
}

export function activityBucketSeconds(range: TimeRange): number {
  return bucketDuration(
    Math.max(MINUTE_MS, range.endMs - range.startMs),
    "activity"
  ) / 1000;
}

export function timeBucketIndex(
  occurredAt: string,
  buckets: TimeBucket[]
): number | null {
  if (buckets.length === 0) return null;
  const timestamp = Date.parse(occurredAt);
  const firstBucket = buckets[0];
  const lastBucket = buckets[buckets.length - 1];
  if (timestamp < firstBucket.startMs || timestamp > lastBucket.endMs) return null;
  const bucketMs = Math.max(MINUTE_MS, firstBucket.endMs - firstBucket.startMs);
  return Math.min(
    buckets.length - 1,
    Math.max(0, Math.floor((timestamp - firstBucket.startMs) / bucketMs))
  );
}

export function chartTickInterval(bucketCount: number): number {
  return Math.max(0, Math.ceil(bucketCount / 12) - 1);
}

function bucketDuration(
  durationMs: number,
  density: TimeSeriesDensity
): number {
  if (density === "activity") {
    if (durationMs <= 3 * HOUR_MS) return MINUTE_MS;
    if (durationMs <= 6 * HOUR_MS) return 5 * MINUTE_MS;
    if (durationMs <= DAY_MS) return 15 * MINUTE_MS;
    if (durationMs <= 2 * DAY_MS) return 30 * MINUTE_MS;
    if (durationMs <= 45 * DAY_MS) return DAY_MS;
    if (durationMs <= 120 * DAY_MS) return 7 * DAY_MS;
    return 30 * DAY_MS;
  }

  if (durationMs <= 30 * MINUTE_MS) return 5 * MINUTE_MS;
  if (durationMs <= HOUR_MS) return 15 * MINUTE_MS;
  if (durationMs <= 3 * HOUR_MS) return HOUR_MS;
  if (durationMs <= 12 * HOUR_MS) return 2 * HOUR_MS;
  if (durationMs <= DAY_MS) return 3 * HOUR_MS;
  if (durationMs <= 2 * DAY_MS) return 6 * HOUR_MS;
  if (durationMs <= 45 * DAY_MS) return DAY_MS;
  if (durationMs <= 120 * DAY_MS) return 7 * DAY_MS;
  return 30 * DAY_MS;
}

function formatAxisLabel(timestamp: number, durationMs: number): string {
  if (durationMs <= 2 * DAY_MS) {
    return new Intl.DateTimeFormat("en-US", {
      hour: "numeric",
      minute: "2-digit",
    }).format(new Date(timestamp));
  }
  if (durationMs <= 120 * DAY_MS) {
    return new Intl.DateTimeFormat("en-US", {
      month: "short",
      day: "numeric",
    }).format(new Date(timestamp));
  }
  return new Intl.DateTimeFormat("en-US", {
    month: "short",
    year: "numeric",
  }).format(new Date(timestamp));
}

function formatTooltipLabel(timestamp: number, bucketMs: number): string {
  const dateOptions: Intl.DateTimeFormatOptions = {
    month: "short",
    day: "numeric",
    year: "numeric",
  };
  if (bucketMs < DAY_MS) {
    dateOptions.hour = "numeric";
    dateOptions.minute = "2-digit";
  }
  return new Intl.DateTimeFormat("en-US", dateOptions).format(
    new Date(timestamp),
  );
}
