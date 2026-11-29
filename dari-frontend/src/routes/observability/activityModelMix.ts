import type { RoutingActivitySeriesPoint } from "@/lib/routingActivity";
import {
  compareThinkingLevels,
  thinkingLevelLabel,
  type ReasoningEffort,
} from "../../lib/reasoning";
import { sum } from "./activityMetrics";
import { modelColorMap, thinkingLevelColor } from "./modelColors";

export type ActivityMetric = "messages" | "tokens" | "spend";

export const activityMetricLabels: Record<ActivityMetric, string> = {
  messages: "Messages Sent",
  tokens: "Tokens",
  spend: "Provider Spend",
};

/** What a chart's series are: one per model, or one per thinking level. */
export type ActivityGroupBy = "model" | "thinking";

export const activityGroupByLabels: Record<ActivityGroupBy, string> = {
  model: "Model",
  thinking: "Thinking Level",
};

export const NO_THINKING_LEVEL_LABEL = "No Thinking Level";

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

/** The series a point belongs to. */
export function seriesGroupLabel(
  point: RoutingActivitySeriesPoint,
  groupBy: ActivityGroupBy,
): string {
  if (groupBy === "model") return point.model;
  return point.thinking_level === null
    ? NO_THINKING_LEVEL_LABEL
    : thinkingLevelLabel(point.thinking_level);
}

/**
 * One row per series, with its color. Models rank by model steps; thinking
 * levels run from the highest down, each always in the same color, with the
 * steps that have none last.
 */
export function activityMixRows(
  series: RoutingActivitySeriesPoint[],
  metric: ActivityMetric,
  groupBy: ActivityGroupBy,
): Array<{ label: string; value: number; color: string }> {
  const groups = new Map<
    string,
    {
      points: RoutingActivitySeriesPoint[];
      modelSteps: number;
      thinkingLevel: ReasoningEffort | null;
    }
  >();
  for (const point of series) {
    const label = seriesGroupLabel(point, groupBy);
    const group = groups.get(label) ?? {
      points: [],
      modelSteps: 0,
      thinkingLevel: point.thinking_level,
    };
    group.points.push(point);
    group.modelSteps += point.model_steps;
    groups.set(label, group);
  }

  const ranked = [...groups].sort(([leftLabel, left], [rightLabel, right]) =>
    groupBy === "thinking"
      ? compareThinkingLevels(right.thinkingLevel, left.thinkingLevel)
      : right.modelSteps - left.modelSteps ||
        leftLabel.localeCompare(rightLabel),
  );
  const modelColors = modelColorMap(ranked.map(([label]) => label));
  return ranked.map(([label, group]) => ({
    label,
    value: activityMetricValue(group.points, metric) ?? 0,
    color:
      groupBy === "thinking"
        ? thinkingLevelColor(group.thinkingLevel)
        : (modelColors.get(label) ?? ""),
  }));
}
