import type { RoutingActivityRouterSummary } from "@/lib/routingActivity";

export const ROUTER_CARD_BUCKET_SECONDS = 60 * 60;
export const ROUTER_CARD_BUCKET_COUNT = 24;

export function routerCardActivityRange(nowMs: number = Date.now()): {
  start: Date;
  end: Date;
} {
  return {
    start: new Date(nowMs - ROUTER_CARD_BUCKET_COUNT * ROUTER_CARD_BUCKET_SECONDS * 1000),
    end: new Date(nowMs),
  };
}

export function routerMessageVolumeBuckets(
  activity: RoutingActivityRouterSummary,
  fromAt: string,
  bucketSeconds: number,
  bucketCount: number = ROUTER_CARD_BUCKET_COUNT,
): number[] {
  const startMs = Date.parse(fromAt);
  const bucketMs = bucketSeconds * 1000;
  const buckets = Array<number>(bucketCount).fill(0);
  if (!Number.isFinite(startMs) || bucketMs <= 0) return buckets;

  for (const point of activity.series) {
    const pointMs = Date.parse(point.bucket_start);
    const index = Math.round((pointMs - startMs) / bucketMs);
    if (index >= 0 && index < buckets.length) {
      buckets[index] += point.messages_sent;
    }
  }
  return buckets;
}

export function hasRouterActivity(
  activity: RoutingActivityRouterSummary | null,
): boolean {
  if (!activity) return false;
  return (
    activity.completed_requests +
      activity.provider_error_requests +
      activity.selector_error_requests +
      activity.aborted_requests >
    0
  );
}

export function formatRouterMessageCount(value: number): string {
  return new Intl.NumberFormat("en-US", {
    notation: value >= 10_000 ? "compact" : "standard",
    maximumFractionDigits: 1,
  }).format(value);
}

export function formatRouterUsd(value: string): string {
  const amount = Number(value);
  if (!Number.isFinite(amount)) return "—";
  const magnitude = Math.abs(amount);
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: magnitude < 0.01 ? 3 : 2,
    maximumFractionDigits: magnitude < 0.01 ? 4 : 2,
  }).format(amount);
}
