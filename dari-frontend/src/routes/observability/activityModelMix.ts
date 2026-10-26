import type { RoutingActivitySeriesPoint } from "@/lib/routingActivity";
import { routeLabel } from "../../lib/reasoning";
import { sum } from "./activityMetrics";

export type ActivityMetric = "messages" | "tokens" | "spend";

export const activityMetricLabels: Record<ActivityMetric, string> = {
  messages: "Messages Sent",
  tokens: "Tokens",
  spend: "Provider Spend",
};

export function activityMetricValue(
  points: RoutingActivitySeriesPoint[],
  metric: ActivityMetric,
): number | null {
  if (metric === "messages") {
    return sum(points.map((point) => point.messages_sent));
  }
  if (metric === "tokens") {
    return sum(points.map((point) => point.provider_total_tokens));
  }
  const priced = points.flatMap((point) =>
    point.provider_spend_usd === null ? [] : [Number(point.provider_spend_usd)],
  );
  return priced.length > 0 ? sum(priced) : null;
}

export function seriesRouteLabel(point: RoutingActivitySeriesPoint): string {
  return routeLabel(point.model, point.thinking_level);
}

export function activityModelMixRows(
  series: RoutingActivitySeriesPoint[],
  metric: ActivityMetric,
): Array<{ label: string; value: number }> {
  const pointsByModel = new Map<string, RoutingActivitySeriesPoint[]>();
  const modelSteps = new Map<string, number>();

  for (const point of series) {
    const label = seriesRouteLabel(point);
    const modelPoints = pointsByModel.get(label) ?? [];
    modelPoints.push(point);
    pointsByModel.set(label, modelPoints);
    modelSteps.set(label, (modelSteps.get(label) ?? 0) + point.model_steps);
  }

  return Array.from(pointsByModel, ([label, points]) => ({
    label,
    value: activityMetricValue(points, metric) ?? 0,
  })).sort(
    (left, right) =>
      (modelSteps.get(right.label) ?? 0) - (modelSteps.get(left.label) ?? 0) ||
      left.label.localeCompare(right.label),
  );
}
