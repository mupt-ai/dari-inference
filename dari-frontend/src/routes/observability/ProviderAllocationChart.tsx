import { useMemo, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import type { RoutingActivityModel } from "@/lib/routingActivity";
import { routeLabel } from "@/lib/reasoning";
import { SectionHeader } from "@/routes/observability/activityComponents";
import {
  formatNumber,
  formatProviderName,
  formatUsd,
} from "@/routes/observability/activityMetrics";
import {
  OTHER_MODELS_COLOR,
  modelRouteKey,
} from "@/routes/observability/modelColors";
import { cn } from "@/lib/utils";

type Metric = "steps" | "tokens" | "spend";

type ChartRow = {
  provider: string;
  providerLabel: string;
  total: number;
  modelSteps: number;
} & Record<string, string | number>;

const metricLabels: Record<Metric, string> = {
  steps: "Model Steps",
  tokens: "Tokens",
  spend: "Provider Spend",
};

export function ProviderAllocationChart({
  models,
  colors,
  hiddenModelIds = [],
}: {
  models: RoutingActivityModel[];
  colors: Map<string, string>;
  hiddenModelIds?: string[];
}) {
  const [metric, setMetric] = useState<Metric>("steps");
  const [hoveredSegmentKey, setHoveredSegmentKey] = useState<string | null>(
    null,
  );
  const { rows, segmentSlots, unpricedModelCount } = useMemo(
    () => buildChartData(models, colors, metric, hiddenModelIds),
    [colors, hiddenModelIds, metric, models],
  );
  const formatter = metric === "spend" ? formatSpend : formatNumber;

  return (
    <div className="flex min-h-80 flex-col">
      <SectionHeader
        title="Provider & Model Allocation"
        action={
          <div
            className="inline-flex border border-border bg-background p-0.5"
            role="group"
            aria-label="Provider allocation metric"
          >
            {(Object.keys(metricLabels) as Metric[]).map((option, index) => (
              <button
                key={option}
                type="button"
                onClick={() => setMetric(option)}
                aria-pressed={metric === option}
                className={cn(
                  "h-7 px-2 text-[11px] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
                  index > 0 && "border-l border-border",
                  metric === option
                    ? "bg-foreground text-background"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                {metricLabels[option]}
              </button>
            ))}
          </div>
        }
      />

      <div
        className="mt-4 h-64 min-w-0 select-none"
        role="img"
        aria-label={`${metricLabels[metric]} by provider and selected model`}
        onMouseDown={(event) => event.preventDefault()}
      >
        <ResponsiveContainer width="100%" height="100%">
          <BarChart
            data={rows}
            layout="vertical"
            margin={{ top: 4, right: 8, bottom: 0, left: 0 }}
          >
            <CartesianGrid
              stroke="hsl(var(--border))"
              strokeDasharray="3 3"
              horizontal={false}
            />
            <XAxis
              type="number"
              allowDecimals={metric !== "steps"}
              tickFormatter={formatter}
              tick={{ fill: "hsl(var(--muted-foreground))", fontSize: 10 }}
              tickLine={false}
              axisLine={{ stroke: "hsl(var(--border))" }}
            />
            <YAxis
              type="category"
              dataKey="providerLabel"
              width={84}
              tick={{ fill: "hsl(var(--muted-foreground))", fontSize: 10 }}
              tickLine={false}
              axisLine={false}
            />
            <Tooltip
              cursor={{ fill: "hsl(var(--muted) / 0.25)" }}
              content={
                <ProviderChartTooltip
                  metric={metric}
                  formatter={formatter}
                  hoveredSegmentKey={hoveredSegmentKey}
                />
              }
            />
            {segmentSlots.map((slot) => (
              <Bar
                key={slot}
                dataKey={`slot${slot}`}
                stackId="models"
                maxBarSize={28}
                isAnimationActive={false}
              >
                {rows.map((row) => (
                  <Cell
                    key={row.provider}
                    fill={String(row[`slot${slot}Color`] ?? OTHER_MODELS_COLOR)}
                    onMouseEnter={() =>
                      setHoveredSegmentKey(`${row.provider}:slot${slot}`)
                    }
                    onMouseLeave={() => setHoveredSegmentKey(null)}
                  />
                ))}
              </Bar>
            ))}
          </BarChart>
        </ResponsiveContainer>
      </div>
      {metric === "spend" && unpricedModelCount > 0 ? (
        <p className="mt-2 text-[10px] text-muted-foreground">
          {unpricedModelCount === 1
            ? "Excludes 1 model with unknown pricing."
            : `Excludes ${unpricedModelCount} models with unknown pricing.`}
        </p>
      ) : null}
    </div>
  );
}

function ProviderChartTooltip({
  active,
  payload,
  metric,
  formatter,
  hoveredSegmentKey,
}: {
  active?: boolean;
  payload?: Array<{
    dataKey?: string | number;
    payload?: ChartRow;
    value?: number | string;
  }>;
  metric: Metric;
  formatter: (value: number) => string;
  hoveredSegmentKey: string | null;
}) {
  const visible = payload?.filter((item) => Number(item.value) > 0) ?? [];
  const row = visible[0]?.payload;
  if (!active || visible.length === 0 || !row) return null;

  return (
    <div className="min-w-56 border border-border bg-popover p-3 text-xs shadow-lg">
      <div className="font-medium text-foreground">{row.providerLabel}</div>
      <div className="mt-0.5 text-[10px] text-muted-foreground">
        {metricLabels[metric]}
      </div>
      <div className="mt-3 space-y-1.5">
        {visible.map((item) => {
          const slot = String(item.dataKey ?? "");
          const model = String(row[`${slot}Model`] ?? "Model");
          const color = String(row[`${slot}Color`] ?? OTHER_MODELS_COLOR);
          const isHovered =
            hoveredSegmentKey === `${row.provider}:${slot}`;
          return (
            <div key={slot} className="flex items-center justify-between gap-5">
              <span className="flex min-w-0 items-center gap-2">
                <span
                  className="size-2 shrink-0"
                  style={{ backgroundColor: color }}
                  aria-hidden="true"
                />
                <span
                  className={cn(
                    "max-w-48 truncate text-muted-foreground",
                    isHovered && "text-brand",
                  )}
                  title={model}
                >
                  {model}
                </span>
              </span>
              <span className="shrink-0 tabular-nums text-foreground">
                {formatter(Number(item.value))}
              </span>
            </div>
          );
        })}
      </div>
      <div className="mt-3 flex items-center justify-between border-t border-border pt-2">
        <span className="text-muted-foreground">Total</span>
        <span className="tabular-nums text-foreground">
          {formatter(row.total)}
        </span>
      </div>
    </div>
  );
}

function buildChartData(
  models: RoutingActivityModel[],
  colors: Map<string, string>,
  metric: Metric,
  hiddenModelIds: string[],
) {
  const grouped = new Map<string, RoutingActivityModel[]>();
  for (const model of models) {
    if (!model.provider) continue;
    grouped.set(model.provider, [
      ...(grouped.get(model.provider) ?? []),
      model,
    ]);
  }

  let maxSegments = 0;
  let unpricedModelCount = 0;
  const rows = Array.from(grouped, ([provider, providerModels]) => {
    const segments = new Map<
      string,
      { label: string; value: number; color: string }
    >();
    for (const model of providerModels) {
      const key = modelRouteKey(model.model, model.thinking_level, model.provider);
      if (hiddenModelIds.includes(key)) continue;
      if (metric === "spend" && model.provider_spend_usd === null) {
        unpricedModelCount += 1;
        continue;
      }
      const current = segments.get(key);
      const value = metricValue(model, metric);
      segments.set(key, {
        label: routeLabel(model.model, model.thinking_level),
        value: (current?.value ?? 0) + value,
        color: colors.get(key) ?? OTHER_MODELS_COLOR,
      });
    }
    const orderedSegments = Array.from(segments.values())
      .filter((segment) => segment.value > 0)
      .sort((left, right) => right.value - left.value);
    maxSegments = Math.max(maxSegments, orderedSegments.length);
    const row: ChartRow = {
      provider,
      providerLabel: formatProviderName(provider),
      total: orderedSegments.reduce(
        (total, segment) => total + segment.value,
        0,
      ),
      modelSteps: providerModels.reduce(
        (total, model) => total + model.model_steps,
        0,
      ),
    };
    orderedSegments.forEach((segment, index) => {
      row[`slot${index}`] = segment.value;
      row[`slot${index}Model`] = segment.label;
      row[`slot${index}Color`] = segment.color;
    });
    return row;
  }).sort(
    (left, right) =>
      right.modelSteps - left.modelSteps ||
      left.providerLabel.localeCompare(right.providerLabel),
  );

  return {
    rows,
    segmentSlots: Array.from({ length: maxSegments }, (_, index) => index),
    unpricedModelCount,
  };
}

function metricValue(model: RoutingActivityModel, metric: Metric): number {
  if (metric === "steps") return model.model_steps;
  if (metric === "tokens") return model.provider_total_tokens;
  return Number(model.provider_spend_usd ?? 0);
}

function formatSpend(value: number): string {
  return formatUsd(value, true);
}
