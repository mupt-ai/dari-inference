import { useMemo, useState } from "react";
import { Binary, Coins, DatabaseZap, KeyRound, MessageSquareText, Percent, PiggyBank } from "lucide-react";
import { Link } from "react-router-dom";

import { Skeleton } from "@/components/ui/skeleton";
import type { RoutingActivityOverview } from "@/lib/routingActivity";
import { ActivityModelMixPanel } from "@/routes/observability/ActivityModelMixPanel";
import { CacheChart } from "@/routes/observability/CacheChart";
import { KeySourcePanel } from "@/routes/observability/KeySourcePanel";
import {
  MetricBand,
  Panel,
} from "@/routes/observability/activityComponents";
import {
  formatNumber,
  formatPercent,
  formatShortDate,
  formatUsd,
  savingsRate,
} from "@/routes/observability/activityMetrics";
import { activityFilterSearchParams } from "@/routes/observability/activityFilterState";
import {
  SortableTableHeader,
  type TableSort,
} from "@/routes/observability/SortableTableHeader";
import type {
  DashboardFilters,
  TimeRange,
} from "@/routes/observability/types";
import { cn } from "@/lib/utils";

type ApiKeySortColumn = "messages" | "spend" | "tokens" | "latest";

const API_KEY_SORT_DEFAULTS: Record<ApiKeySortColumn, "asc" | "desc"> = {
  messages: "desc",
  spend: "desc",
  tokens: "desc",
  latest: "desc",
};

export function OverviewView({
  overview,
  timeRange,
  filters,
}: {
  overview: RoutingActivityOverview | null;
  timeRange: TimeRange;
  filters: DashboardFilters;
}) {
  const [apiKeySort, setApiKeySort] = useState<TableSort<ApiKeySortColumn>>({
    column: "messages",
    direction: "desc",
  });
  const apiKeys = useMemo(
    () => sortApiKeys(overview?.api_keys ?? [], apiKeySort),
    [apiKeySort, overview?.api_keys],
  );
  if (!overview || overview.summary.model_steps === 0) {
    return <OverviewSkeleton />;
  }

  const { summary } = overview;
  const promptTokens =
    summary.provider_input_tokens +
    summary.provider_cache_read_tokens +
    summary.provider_cache_write_tokens;
  const cacheShare = promptTokens
    ? summary.provider_cache_read_tokens / promptTokens
    : 0;
  const providerSpend = Number(summary.provider_spend_usd ?? 0);
  const estimatedSavings =
    summary.savings_vs_most_expensive_usd === null
      ? null
      : Number(summary.savings_vs_most_expensive_usd);
  const estimatedSavingsRate = savingsRate(providerSpend, estimatedSavings);

  return (
    <div className="space-y-6">
      <MetricBand
        metrics={[
          {
            label: "Messages Sent",
            value: formatNumber(summary.messages_sent),
            detail: `${formatNumber(summary.model_steps)} Total Model Steps`,
            icon: MessageSquareText,
          },
          {
            label: "Provider Spend",
            value: formatUsd(providerSpend),
            detail: "Selected Model Inference",
            icon: Coins,
          },
          {
            label: "Estimated Savings",
            value: estimatedSavings === null ? "—" : formatUsd(estimatedSavings),
            detail: "Vs Most Expensive Enabled Model",
            tone:
              estimatedSavings === null || estimatedSavings === 0
                ? "default"
                : estimatedSavings > 0
                  ? "good"
                  : "bad",
            icon: PiggyBank,
          },
          {
            label: "Savings Rate",
            value:
              estimatedSavingsRate === null
                ? "—"
                : formatPercent(estimatedSavingsRate),
            detail: "Vs Most Expensive Enabled Model",
            tone:
              estimatedSavingsRate === null || estimatedSavingsRate === 0
                ? "default"
                : estimatedSavingsRate > 0
                  ? "good"
                  : "bad",
            icon: Percent,
          },
          {
            label: "Provider Tokens",
            value: formatNumber(summary.provider_total_tokens),
            detail: `${formatNumber(promptTokens)} Prompt · ${formatNumber(summary.provider_output_tokens)} Output`,
            icon: Binary,
          },
          {
            label: "Cache-Read Share",
            value: formatPercent(cacheShare),
            detail: `${formatNumber(summary.provider_cache_read_tokens)} Cached Input Tokens`,
            icon: DatabaseZap,
          },
        ]}
      />

      <ActivityModelMixPanel
        series={overview.series}
        timeRange={timeRange}
        title="Usage & Spend"
      />

      <KeySourcePanel keySources={overview.key_sources} />

      <div className="grid gap-6 xl:h-[23.5rem] xl:grid-cols-2">
        <Panel className="h-full p-4">
          <CacheChart
            series={overview.series}
            summary={summary}
            timeRange={timeRange}
          />
        </Panel>

        <Panel className="flex min-h-0 flex-col">
          <div className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
            <table className="w-full table-fixed text-left text-xs">
              <colgroup>
                <col className="w-[42%]" />
                <col className="w-[13%]" />
                <col className="w-[12%]" />
                <col className="w-[13%]" />
                <col className="w-1/5" />
              </colgroup>
              <thead className="sticky top-0 z-10 border-b border-border bg-card text-[11px] text-muted-foreground">
                <tr>
                  <th className="px-4 py-4 text-base font-medium text-foreground">
                    API Keys
                  </th>
                  <SortableTableHeader
                    column="messages"
                    label="Messages Sent"
                    sort={apiKeySort}
                    defaultDirection={API_KEY_SORT_DEFAULTS.messages}
                    align="right"
                    onSort={setNextApiKeySort}
                  />
                  <SortableTableHeader
                    column="spend"
                    label="Spend"
                    sort={apiKeySort}
                    defaultDirection={API_KEY_SORT_DEFAULTS.spend}
                    align="right"
                    onSort={setNextApiKeySort}
                  />
                  <SortableTableHeader
                    column="tokens"
                    label="Tokens"
                    sort={apiKeySort}
                    defaultDirection={API_KEY_SORT_DEFAULTS.tokens}
                    align="right"
                    onSort={setNextApiKeySort}
                  />
                  <SortableTableHeader
                    column="latest"
                    label="Latest"
                    sort={apiKeySort}
                    defaultDirection={API_KEY_SORT_DEFAULTS.latest}
                    align="right"
                    onSort={setNextApiKeySort}
                  />
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {apiKeys.map((row) => {
                  const spend = formatTopKeySpend(row.provider_spend_usd);
                  const identity = (
                    <span className="flex min-w-0 items-start gap-3">
                      <span className="mt-0.5 flex size-7 shrink-0 items-center justify-center border border-border bg-muted/40 text-muted-foreground">
                        <KeyRound className="size-3.5" aria-hidden="true" />
                      </span>
                      <span className="min-w-0 space-y-0.5">
                        <span className="block truncate leading-4 text-foreground transition-colors group-hover:text-brand">
                          {row.label}
                        </span>
                        <span className="block truncate text-[11px] leading-4 text-muted-foreground transition-colors group-hover:text-brand">
                          {row.assigned_user_name ?? "Shared / Unassigned"}
                        </span>
                        <span className="block truncate font-mono text-[10px] leading-4 text-muted-foreground/80 transition-colors group-hover:text-brand">
                          {row.key_prefix
                            ? `${row.key_prefix}…`
                            : "No Key Attribution"}
                        </span>
                      </span>
                    </span>
                  );
                  return (
                    <tr
                      key={row.api_key_id ?? "unattributed"}
                      className="group hover:bg-muted/20"
                    >
                      <td className="px-4 py-2">
                        {row.api_key_id ? (
                          <Link
                            to={peopleKeyHref(row.api_key_id, filters)}
                            className="block min-h-11 min-w-0 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                            aria-label={`Open People & Keys for ${row.label}`}
                          >
                            {identity}
                          </Link>
                        ) : (
                          identity
                        )}
                      </td>
                      <td className="px-3 py-2 text-right align-middle tabular-nums">
                        {formatNumber(row.messages_sent)}
                      </td>
                      <td className="px-3 py-2 text-right align-middle tabular-nums">
                        {spend}
                      </td>
                      <td className="px-3 py-2 text-right align-middle tabular-nums">
                        {formatNumber(row.provider_total_tokens)}
                      </td>
                      <td
                        className="truncate whitespace-nowrap px-4 py-2 text-right align-middle text-muted-foreground"
                        title={formatShortDate(row.latest_at)}
                      >
                        {formatShortDate(row.latest_at)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </Panel>
      </div>
    </div>
  );

  function setNextApiKeySort(column: ApiKeySortColumn) {
    setApiKeySort((current) => ({
      column,
      direction:
        current.column === column
          ? current.direction === "asc"
            ? "desc"
            : "asc"
          : API_KEY_SORT_DEFAULTS[column],
    }));
  }
}

function sortApiKeys(
  rows: RoutingActivityOverview["api_keys"],
  sort: TableSort<ApiKeySortColumn>,
): RoutingActivityOverview["api_keys"] {
  return [...rows].sort((left, right) => {
    const leftValue = apiKeySortValue(left, sort.column);
    const rightValue = apiKeySortValue(right, sort.column);
    const compared =
      leftValue === rightValue ? 0 : leftValue < rightValue ? -1 : 1;
    return (
      (sort.direction === "asc" ? compared : -compared) ||
      left.label.localeCompare(right.label)
    );
  });
}

function apiKeySortValue(
  row: RoutingActivityOverview["api_keys"][number],
  column: ApiKeySortColumn,
): number {
  if (column === "messages") return row.messages_sent;
  if (column === "tokens") return row.provider_total_tokens;
  if (column === "latest") return Date.parse(row.latest_at);
  return Number(row.provider_spend_usd ?? 0);
}

function formatTopKeySpend(value: string | null): string {
  return `$${Number(value ?? 0).toFixed(3)}`;
}

function peopleKeyHref(apiKeyId: string, filters: DashboardFilters): string {
  const params = activityFilterSearchParams({
    ...filters,
    peopleOrKeys: [`key:${apiKeyId}`],
  });
  params.set("focus_key", apiKeyId);
  return `/activity/people?${params}`;
}

function OverviewSkeleton() {
  return (
    <div className="space-y-6" aria-label="No activity in this range">
      <div className="grid gap-px border border-border bg-border sm:grid-cols-2 xl:grid-cols-5">
        {Array.from({ length: 5 }, (_, index) => (
          <div key={index} className="bg-card px-4 py-3">
            <Skeleton className="h-3 w-28" />
            <Skeleton className="mt-2 h-6 w-20" />
            <Skeleton className="mt-2 h-3 w-36" />
          </div>
        ))}
      </div>

      <Panel>
        <div className="grid xl:grid-cols-[minmax(0,1.7fr)_minmax(18rem,0.8fr)]">
          <div className="min-w-0 p-4 xl:border-r xl:border-border">
            <SkeletonHeader title="Usage & Spend" />
            <ChartSkeleton />
          </div>
          <div className="min-w-0 border-t border-border p-4 xl:border-t-0">
            <SkeletonHeader title="Model Mix" />
            <div className="mt-7 space-y-5">
              {Array.from({ length: 5 }, (_, index) => (
                <Skeleton key={index} className="h-2 w-full" />
              ))}
            </div>
          </div>
        </div>
      </Panel>

      <div className="grid gap-6 xl:h-[23.5rem] xl:grid-cols-2">
        <Panel className="h-full p-4">
          <SkeletonHeader title="Prompt Token Caching" />
          <ChartSkeleton compact />
        </Panel>
        <Panel className="h-full">
          <div className="border-b border-border px-4 py-4">
            <h2 className="text-base font-medium text-balance">API Keys</h2>
          </div>
          <div className="space-y-4 p-4">
            {Array.from({ length: 5 }, (_, index) => (
              <div key={index} className="flex items-center gap-4">
                <Skeleton className="size-7 shrink-0" />
                <Skeleton className="h-3 flex-1" />
                <Skeleton className="h-3 w-10" />
                <Skeleton className="h-3 w-12" />
                <Skeleton className="h-3 w-16" />
              </div>
            ))}
          </div>
        </Panel>
      </div>
    </div>
  );
}

function SkeletonHeader({ title }: { title: string }) {
  return (
    <div className="flex items-center justify-between gap-4">
      <div>
        <h2 className="text-base font-medium text-balance">{title}</h2>
        <p className="mt-1 text-xs text-muted-foreground">
          No activity in this range.
        </p>
      </div>
      <Skeleton className="h-7 w-28" />
    </div>
  );
}

function ChartSkeleton({ compact = false }: { compact?: boolean }) {
  return (
    <div
      className={cn(
        "mt-5 flex items-end gap-3 border-b border-l border-border px-4 pb-1",
        compact ? "h-44" : "h-52"
      )}
      aria-hidden="true"
    >
      {[35, 58, 28, 72, 46, 64, 38].map((height, index) => (
        <Skeleton
          key={index}
          className="min-w-0 flex-1"
          style={{ height: `${height}%` }}
        />
      ))}
    </div>
  );
}
