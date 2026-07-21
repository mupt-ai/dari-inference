import { useMemo, useState } from "react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import type {
  RoutingActivityActivePeoplePoint,
  RoutingActivityComparisonUser,
  RoutingActivityPersonSeriesPoint,
} from "@/lib/routingPeopleActivity";
import { cn } from "@/lib/utils";
import {
  SearchableMultiSelect,
  type MultiSelectOption,
} from "@/routes/observability/SearchableMultiSelect";
import {
  formatNumber,
  formatUsd,
} from "@/routes/observability/activityMetrics";
import {
  activePeopleTitle,
  buildActivePeopleRows,
  buildComparisonRows,
  type ComparisonMetric,
  type PeopleChartRow,
} from "@/routes/observability/peopleActivityMetrics";
import {
  buildTimeBuckets,
  chartTickInterval,
} from "@/routes/observability/timeSeries";
import type { TimeRange } from "@/routes/observability/types";

const COMPARISON_METRICS: Array<{
  value: ComparisonMetric;
  label: string;
}> = [
  { value: "messages", label: "Messages Sent" },
  { value: "tokens", label: "Tokens" },
  { value: "conversations", label: "Conversations" },
  { value: "spend", label: "Spend" },
];

const PERSON_COLORS = [
  "var(--chart-amber)",
  "var(--chart-cyan)",
  "var(--chart-green)",
  "var(--chart-blue)",
  "var(--chart-orange)",
  "var(--chart-violet)",
  "var(--chart-red)",
  "var(--chart-rose)",
  "var(--chart-lime)",
  "var(--chart-indigo)",
];

export function PeopleActivityCharts({
  activeSeries,
  comparisonUsers,
  series,
  peopleOptions,
  selectedPersonIds,
  onSelectedPersonIdsChange,
  timeRange,
}: {
  activeSeries: RoutingActivityActivePeoplePoint[];
  comparisonUsers: RoutingActivityComparisonUser[];
  series: RoutingActivityPersonSeriesPoint[];
  peopleOptions: MultiSelectOption[];
  selectedPersonIds: string[];
  onSelectedPersonIdsChange: (userIds: string[]) => void;
  timeRange: TimeRange;
}) {
  const [metric, setMetric] = useState<ComparisonMetric>("messages");
  const buckets = useMemo(
    () => buildTimeBuckets(timeRange, "activity"),
    [timeRange],
  );
  const activeRows = useMemo(
    () => buildActivePeopleRows(activeSeries, buckets),
    [activeSeries, buckets],
  );
  const comparisonRows = useMemo(
    () => buildComparisonRows(series, buckets, selectedPersonIds, metric),
    [buckets, metric, selectedPersonIds, series],
  );
  const selectedPeople = comparisonUsers.filter((user) =>
    selectedPersonIds.includes(user.id),
  );
  const tickInterval = chartTickInterval(buckets.length);
  const activeTitle = activePeopleTitle(buckets);
  const valueFormatter = metricFormatter(metric);

  return (
    <div className="grid items-stretch xl:grid-cols-[minmax(0,0.8fr)_minmax(0,1.2fr)]">
      <section className="flex min-w-0 flex-col border-b border-border p-4 xl:border-b-0 xl:border-r">
        <div>
          <h3 className="text-sm font-medium text-balance">{activeTitle}</h3>
          <p className="mt-1 text-xs leading-5 text-muted-foreground text-pretty">
            Distinct assigned people with routed activity.
          </p>
        </div>

        <div
          className="mt-auto h-60 min-w-0 select-none pt-4"
          role="img"
          aria-label={`${activeTitle} over the selected date range`}
          onMouseDown={(event) => event.preventDefault()}
        >
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart
              data={activeRows}
              margin={{ top: 8, right: 8, bottom: 0, left: 0 }}
            >
              <CartesianGrid
                stroke="hsl(var(--border))"
                strokeDasharray="3 3"
                vertical
              />
              <XAxis
                dataKey="label"
                interval={tickInterval}
                minTickGap={12}
                padding={{ left: 10, right: 10 }}
                tick={{ fill: "hsl(var(--muted-foreground))", fontSize: 10 }}
                tickLine={false}
                axisLine={{ stroke: "hsl(var(--border))" }}
              />
              <YAxis
                width={34}
                allowDecimals={false}
                tickCount={4}
                tick={{ fill: "hsl(var(--muted-foreground))", fontSize: 10 }}
                tickLine={false}
                axisLine={false}
              />
              <Tooltip
                cursor={{ stroke: "hsl(var(--muted-foreground) / 0.45)" }}
                content={<ActivePeopleTooltip />}
              />
              <Area
                type="monotone"
                dataKey="activePeople"
                name="Active People"
                stroke="var(--chart-amber)"
                fill="var(--chart-amber)"
                fillOpacity={0.12}
                strokeWidth={2}
                dot={false}
                activeDot={{ r: 3 }}
                isAnimationActive={false}
              />
            </AreaChart>
          </ResponsiveContainer>
        </div>
        <div className="mt-3 h-4" aria-hidden="true" />
      </section>

      <section className="flex min-w-0 flex-col p-4">
        <div className="flex flex-col gap-3 xl:flex-row xl:items-start xl:justify-between">
          <div className="min-w-0">
            <h3 className="text-sm font-medium text-balance">
              People Comparison
            </h3>
          </div>
          <div className="flex min-w-0 shrink-0 flex-col gap-2 sm:flex-row sm:items-center">
            <SearchableMultiSelect
              value={selectedPersonIds}
              options={peopleOptions}
              onChange={onSelectedPersonIdsChange}
              title="Select People to Compare"
              description="Choose up to ten people to compare within the current date range."
              allLabel="All People"
              countLabel="People"
              ariaLabel="Select people to compare"
              className="w-full min-w-40 sm:w-auto"
              maxSelections={10}
            />
            <div
              className="grid min-w-0 grid-cols-2 gap-px bg-border sm:min-w-72 sm:grid-cols-4"
              role="group"
              aria-label="People comparison metric"
            >
              {COMPARISON_METRICS.map((option) => (
                <button
                  key={option.value}
                  type="button"
                  onClick={() => setMetric(option.value)}
                  aria-pressed={metric === option.value}
                  className={cn(
                    "min-h-7 px-2 py-1 text-[10px] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
                    metric === option.value
                      ? "bg-foreground text-background"
                      : "bg-background text-muted-foreground hover:text-foreground",
                  )}
                >
                  {option.label}
                </button>
              ))}
            </div>
          </div>
        </div>

        {selectedPeople.length === 0 ? (
          <>
            <div className="mt-auto flex h-60 items-center justify-center border border-dashed border-border px-6 pt-4 text-center">
              <div>
                <p className="text-sm text-foreground">No People Selected</p>
                <p className="mt-1 text-xs leading-5 text-muted-foreground">
                  Use the selector above to add people to this comparison.
                </p>
              </div>
            </div>
            <div className="mt-3 h-4" aria-hidden="true" />
          </>
        ) : (
          <>
            <div
              className="mt-auto h-60 min-w-0 select-none pt-4"
              role="img"
              aria-label={`${COMPARISON_METRICS.find((option) => option.value === metric)?.label ?? metric} comparison for selected people`}
              onMouseDown={(event) => event.preventDefault()}
            >
              <ResponsiveContainer width="100%" height="100%">
                <LineChart
                  data={comparisonRows}
                  margin={{ top: 8, right: 8, bottom: 0, left: 0 }}
                >
                  <CartesianGrid
                    stroke="hsl(var(--border))"
                    strokeDasharray="3 3"
                    vertical
                  />
                  <XAxis
                    dataKey="label"
                    interval={tickInterval}
                    minTickGap={12}
                    padding={{ left: 10, right: 10 }}
                    tick={{
                      fill: "hsl(var(--muted-foreground))",
                      fontSize: 10,
                    }}
                    tickLine={false}
                    axisLine={{ stroke: "hsl(var(--border))" }}
                  />
                  <YAxis
                    width={metric === "spend" ? 54 : 46}
                    allowDecimals={metric === "spend"}
                    tickCount={4}
                    tickFormatter={valueFormatter}
                    tick={{
                      fill: "hsl(var(--muted-foreground))",
                      fontSize: 10,
                    }}
                    tickLine={false}
                    axisLine={false}
                  />
                  <Tooltip
                    cursor={{
                      stroke: "hsl(var(--muted-foreground) / 0.45)",
                    }}
                    content={
                      <PeopleComparisonTooltip formatter={valueFormatter} />
                    }
                  />
                  {selectedPeople.map((person) => (
                    <Line
                      key={person.id}
                      type="monotone"
                      dataKey={person.id}
                      name={person.name}
                      stroke={personColor(person.id, peopleOptions)}
                      strokeWidth={2}
                      dot={false}
                      activeDot={{ r: 3 }}
                      isAnimationActive={false}
                    />
                  ))}
                </LineChart>
              </ResponsiveContainer>
            </div>
            <div className="mt-3 flex h-4 flex-nowrap items-center justify-center gap-4 overflow-x-auto text-[10px] text-muted-foreground [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
              {selectedPeople.map((person) => (
                <span
                  key={person.id}
                  className="inline-flex min-w-0 items-center gap-1.5"
                >
                  <span
                    className="size-2 shrink-0"
                    style={{
                      backgroundColor: personColor(person.id, peopleOptions),
                    }}
                    aria-hidden="true"
                  />
                  <span className="max-w-48 truncate" title={person.name}>
                    {person.name}
                  </span>
                </span>
              ))}
            </div>
          </>
        )}
      </section>
    </div>
  );
}

function personColor(
  personId: string,
  people: MultiSelectOption[],
): string {
  const knownIndex = people.findIndex((person) => person.value === personId);
  const index = knownIndex >= 0 ? knownIndex : hashString(personId);
  return PERSON_COLORS[index % PERSON_COLORS.length];
}

function hashString(value: string): number {
  let hash = 0;
  for (let index = 0; index < value.length; index += 1) {
    hash = (hash * 31 + value.charCodeAt(index)) >>> 0;
  }
  return hash;
}

function metricFormatter(metric: ComparisonMetric): (value: number) => string {
  if (metric === "spend") return (value) => formatUsd(value, true);
  return formatNumber;
}

function ActivePeopleTooltip({
  active,
  payload,
}: {
  active?: boolean;
  payload?: Array<{ payload?: PeopleChartRow; value?: number | string }>;
}) {
  const point = payload?.[0];
  if (!active || !point) return null;
  return (
    <div className="min-w-44 border border-border bg-popover p-3 text-xs shadow-lg">
      <div className="font-medium text-foreground">
        {String(point.payload?.tooltipLabel ?? "")}
      </div>
      <div className="mt-2 flex items-center justify-between gap-5">
        <span className="text-muted-foreground">Active People</span>
        <span className="tabular-nums text-foreground">
          {formatNumber(Number(point.value ?? 0))}
        </span>
      </div>
    </div>
  );
}

function PeopleComparisonTooltip({
  active,
  payload,
  formatter,
}: {
  active?: boolean;
  payload?: Array<{
    color?: string;
    name?: string;
    payload?: PeopleChartRow;
    value?: number | string;
  }>;
  formatter: (value: number) => string;
}) {
  if (!active || !payload?.length) return null;
  return (
    <div className="min-w-52 border border-border bg-popover p-3 text-xs shadow-lg">
      <div className="mb-2 font-medium text-foreground">
        {String(payload[0].payload?.tooltipLabel ?? "")}
      </div>
      <div className="space-y-1.5">
        {payload.map((item) => (
          <div
            key={item.name}
            className="flex items-center justify-between gap-5"
          >
            <span className="flex min-w-0 items-center gap-2">
              <span
                className="size-2 shrink-0"
                style={{ backgroundColor: item.color }}
                aria-hidden="true"
              />
              <span className="max-w-44 truncate text-muted-foreground">
                {item.name}
              </span>
            </span>
            <span className="shrink-0 tabular-nums text-foreground">
              {formatter(Number(item.value ?? 0))}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}
