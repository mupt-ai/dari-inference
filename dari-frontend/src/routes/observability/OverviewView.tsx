import { useState } from "react";
import { Binary, Coins, DatabaseZap, KeyRound, MessageSquareText } from "lucide-react";

import { Skeleton } from "@/components/ui/skeleton";
import type { RoutingActivityOverview } from "@/lib/routingActivity";
import { ActivityChart } from "@/routes/observability/ActivityChart";
import { CacheChart } from "@/routes/observability/CacheChart";
import {
  HorizontalBars,
  MetricBand,
  Panel,
  SectionHeader,
} from "@/routes/observability/activityComponents";
import {
  formatNumber,
  formatPercent,
  formatShortDate,
  formatUsd,
} from "@/routes/observability/activityMetrics";
import { modelColor } from "@/routes/observability/modelColors";
import type { TimeRange } from "@/routes/observability/types";
import { cn } from "@/lib/utils";

export function OverviewView({
  overview,
  timeRange,
}: {
  overview: RoutingActivityOverview | null;
  timeRange: TimeRange;
}) {
  const [hiddenModels, setHiddenModels] = useState<string[]>([]);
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
  const modelsByName = new Map<string, number>();
  for (const row of overview.model_mix) {
    modelsByName.set(
      row.model,
      (modelsByName.get(row.model) ?? 0) + row.model_steps
    );
  }
  const models = Array.from(modelsByName, ([model, modelSteps]) => ({
    label: model,
    value: modelSteps,
    color: modelColor(model),
  })).sort((left, right) => right.value - left.value);
  const providerSpend = Number(summary.provider_spend_usd ?? 0);
  const toggleModel = (model: string) => {
    setHiddenModels((current) =>
      current.includes(model)
        ? current.filter((candidate) => candidate !== model)
        : [...current, model]
    );
  };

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

      <Panel>
        <div className="grid xl:grid-cols-[minmax(0,1.7fr)_minmax(18rem,0.8fr)]">
          <div className="flex min-w-0 flex-col p-4 xl:border-r xl:border-border">
            <ActivityChart
              series={overview.series}
              timeRange={timeRange}
              hiddenModels={hiddenModels}
            />
          </div>
          <div className="min-w-0 border-t border-border p-4 xl:border-t-0">
            <SectionHeader
              title="Model Mix"
              description="Request volume (model steps) by selected downstream model."
            />
            <div className="mt-5">
              <HorizontalBars
                rows={models}
                selectedLabels={models
                  .filter((model) => !hiddenModels.includes(model.label))
                  .map((model) => model.label)}
                onToggle={toggleModel}
              />
            </div>
          </div>
        </div>
      </Panel>

      <div className="grid gap-6 xl:h-[23.5rem] xl:grid-cols-2">
        <Panel className="h-full p-4">
          <CacheChart
            series={overview.series}
            summary={summary}
            timeRange={timeRange}
          />
        </Panel>

        <Panel className="flex min-h-0 flex-col">
          <div className="border-b border-border p-4">
            <SectionHeader
              title="Top API Keys"
              description="API keys ranked by messages sent within the current filters."
            />
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden">
            <table className="w-full table-fixed text-left text-xs">
              <colgroup>
                <col className="w-1/2" />
                <col className="w-[14%]" />
                <col className="w-[13%]" />
                <col className="w-[23%]" />
              </colgroup>
              <thead className="sticky top-0 z-10 border-b border-border bg-card text-[11px] text-muted-foreground">
                <tr>
                  <th className="px-4 py-2 font-normal">API Key</th>
                  <th className="px-3 py-2 text-right font-normal">Spend</th>
                  <th className="px-3 py-2 text-center font-normal">Tokens</th>
                  <th className="px-4 py-2 text-right font-normal">Latest</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {overview.top_api_keys.map((row) => {
                  const spend = formatTopKeySpend(row.provider_spend_usd);
                  return (
                    <tr
                      key={row.api_key_id ?? "unattributed"}
                      className="hover:bg-muted/20"
                    >
                      <td className="px-4 py-2">
                        <div className="flex min-w-0 items-start gap-3">
                          <span className="mt-0.5 flex size-7 shrink-0 items-center justify-center border border-border bg-muted/40 text-muted-foreground">
                            <KeyRound className="size-3.5" />
                          </span>
                          <span className="min-w-0 space-y-0.5">
                            <span className="block truncate leading-4 text-foreground">
                              {row.label}
                            </span>
                            <span className="block truncate text-[11px] leading-4 text-muted-foreground">
                              {row.assigned_user_name ?? "Shared / Unassigned"}
                            </span>
                            <span className="block truncate font-mono text-[10px] leading-4 text-muted-foreground/80">
                              {row.key_prefix ? `${row.key_prefix}…` : "No Key Attribution"}
                            </span>
                          </span>
                        </div>
                      </td>
                      <td className="px-3 py-2 text-right align-middle tabular-nums">
                        {spend}
                      </td>
                      <td className="px-3 py-2 text-center align-middle tabular-nums">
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
}

function formatTopKeySpend(value: string | null): string {
  return `$${Number(value ?? 0).toFixed(3)}`;
}

function OverviewSkeleton() {
  return (
    <div className="space-y-6" aria-label="No activity in this range">
      <div className="grid gap-px border border-border bg-border sm:grid-cols-2 xl:grid-cols-4">
        {Array.from({ length: 4 }, (_, index) => (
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
        <Panel className="h-full p-4">
          <SkeletonHeader title="Top API Keys" />
          <div className="mt-6 space-y-4">
            {Array.from({ length: 5 }, (_, index) => (
              <div key={index} className="flex items-center gap-4">
                <Skeleton className="size-7 shrink-0" />
                <Skeleton className="h-3 flex-1" />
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
