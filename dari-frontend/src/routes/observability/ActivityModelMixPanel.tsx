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
  activityGroupByLabels,
  activityMetricLabels,
  activityMixRows,
  type ActivityGroupBy,
  type ActivityMetric,
} from "@/routes/observability/activityModelMix";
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
  const [groupBy, setGroupBy] = useState<ActivityGroupBy>("model");
  const [hidden, setHidden] = useState<string[]>([]);
  const rows = useMemo(
    () => activityMixRows(series, metric, groupBy),
    [groupBy, metric, series],
  );

  const valueFormatter =
    metric === "spend"
      ? (value: number) => formatUsd(value, true)
      : formatNumber;

  const toggle = (label: string) => {
    setHidden((current) =>
      current.includes(label)
        ? current.filter((item) => item !== label)
        : [...current, label],
    );
  };

  return (
    <Panel>
      <div className="grid xl:grid-cols-[minmax(0,1.7fr)_minmax(18rem,0.8fr)]">
        <div className="flex min-w-0 flex-col p-4 xl:border-r xl:border-border">
          <ActivityChart
            series={series}
            timeRange={timeRange}
            title={title}
            groups={rows}
            hidden={hidden}
            groupBy={groupBy}
            onGroupByChange={(next) => {
              setGroupBy(next);
              setHidden([]);
            }}
            metric={metric}
            onMetricChange={setMetric}
          />
        </div>
        <div className="min-w-0 border-t border-border p-4 xl:border-t-0">
          <div className="grid grid-cols-[minmax(0,1fr)_7rem] items-end gap-3">
            <SectionHeader title={`${activityGroupByLabels[groupBy]} Mix`} />
            <div className="whitespace-nowrap text-right text-xs text-muted-foreground">
              {activityMetricLabels[metric]}
            </div>
          </div>
          <div className="mt-5 max-h-[18.75rem] overflow-y-auto overscroll-contain pr-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
            <HorizontalBars
              rows={rows}
              valueFormatter={valueFormatter}
              selectedValues={rows
                .filter((row) => !hidden.includes(row.label))
                .map((row) => row.label)}
              onToggle={toggle}
            />
          </div>
        </div>
      </div>
    </Panel>
  );
}
