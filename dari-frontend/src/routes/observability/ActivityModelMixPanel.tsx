import { useMemo, useState } from "react";

import type { RoutingActivitySeriesPoint } from "@/lib/routingActivity";
import { ActivityChart } from "@/routes/observability/ActivityChart";
import {
  HorizontalBars,
  Panel,
  SectionHeader,
} from "@/routes/observability/activityComponents";
import {
  formatNumber,
  formatUsd,
} from "@/routes/observability/activityMetrics";
import {
  activityMetricLabels,
  activityModelMixRows,
  type ActivityMetric,
} from "@/routes/observability/activityModelMix";
import { modelColorMap } from "@/routes/observability/modelColors";
import type { TimeRange } from "@/routes/observability/types";

export function ActivityModelMixPanel({
  series,
  timeRange,
  title,
}: {
  series: RoutingActivitySeriesPoint[];
  timeRange: TimeRange;
  title: string;
}) {
  const [metric, setMetric] = useState<ActivityMetric>("messages");
  const [hiddenModels, setHiddenModels] = useState<string[]>([]);
  const { models, modelColors } = useMemo(() => {
    const ranked = activityModelMixRows(series, metric);
    const colors = modelColorMap(ranked.map((model) => model.label));
    return {
      models: ranked.map((model) => ({
        ...model,
        color: colors.get(model.label),
      })),
      modelColors: colors,
    };
  }, [metric, series]);

  const valueFormatter =
    metric === "spend"
      ? (value: number) => formatUsd(value, true)
      : formatNumber;

  const toggleModel = (model: string) => {
    setHiddenModels((current) =>
      current.includes(model)
        ? current.filter((item) => item !== model)
        : [...current, model],
    );
  };

  return (
    <Panel>
      <div className="grid xl:grid-cols-[minmax(0,1.7fr)_minmax(18rem,0.8fr)]">
        <div className="flex min-w-0 flex-col p-4 xl:border-r xl:border-border">
          <ActivityChart
            series={series}
            timeRange={timeRange}
            hiddenModels={hiddenModels}
            title={title}
            description={null}
            modelOrder={models.map((model) => model.label)}
            modelColors={modelColors}
            metric={metric}
            onMetricChange={setMetric}
          />
        </div>
        <div className="min-w-0 border-t border-border p-4 xl:border-t-0">
          <div className="grid grid-cols-[minmax(0,1fr)_7rem] items-end gap-3">
            <SectionHeader title="Model Mix" />
            <div className="whitespace-nowrap text-right text-[11px] text-muted-foreground">
              {activityMetricLabels[metric]}
            </div>
          </div>
          <div className="mt-5 max-h-[18.75rem] overflow-y-auto overscroll-contain pr-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
            <HorizontalBars
              rows={models}
              valueFormatter={valueFormatter}
              selectedValues={models
                .filter((model) => !hiddenModels.includes(model.label))
                .map((model) => model.label)}
              onToggle={toggleModel}
            />
          </div>
        </div>
      </div>
    </Panel>
  );
}
