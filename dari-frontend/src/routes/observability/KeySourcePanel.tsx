import { HelpTooltip } from "@/components/EvalFormSections";
import type { RoutingActivityKeySource } from "@/lib/routingActivity";
import {
  resolvedKeySourceDetail,
  resolvedKeySourceLabel,
} from "@/lib/providerKeySource";
import { Panel } from "@/routes/observability/activityComponents";
import {
  formatNumber,
  formatPercent,
  formatUsd,
} from "@/routes/observability/activityMetrics";

export function KeySourcePanel({
  keySources,
}: {
  keySources: RoutingActivityKeySource[];
}) {
  if (keySources.length === 0) return null;

  const totalSpend = keySources.reduce(
    (total, row) => total + Number(row.provider_spend_usd ?? 0),
    0,
  );
  const hasSubscription = keySources.some(
    (row) => row.key_source === "subscription",
  );

  return (
    <Panel className="p-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="inline-flex items-center gap-1.5 text-base font-medium text-balance">
          Spend by Payment Source
          {hasSubscription ? (
            <HelpTooltip label="About Spend by Payment Source">
              Subscription steps run on a personal plan; their spend is what the
              same traffic would have cost on the provider API.
            </HelpTooltip>
          ) : null}
        </h2>
      </div>

      <table className="mt-4 w-full table-fixed text-left text-xs">
        <colgroup>
          <col className="w-[40%]" />
          <col className="w-[15%]" />
          <col className="w-[15%]" />
          <col className="w-[15%]" />
          <col className="w-[15%]" />
        </colgroup>
        <thead className="border-b border-border text-xs text-faint">
          <tr>
            <th className="px-3 py-2 font-normal">Source</th>
            <th className="px-3 py-2 text-right font-normal">Steps</th>
            <th className="px-3 py-2 text-right font-normal">Cache Write</th>
            <th className="px-3 py-2 text-right font-normal">Spend</th>
            <th className="px-3 py-2 text-right font-normal">Share</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {keySources.map((row) => {
            const spend = Number(row.provider_spend_usd ?? 0);
            return (
              <tr key={row.key_source ?? "unknown"} className="hover:bg-muted/20">
                <td className="px-3 py-2">
                  <span className="block leading-4 text-foreground">
                    {resolvedKeySourceLabel(row.key_source)}
                  </span>
                  <span className="block truncate text-xs leading-4 text-muted-foreground">
                    {resolvedKeySourceDetail(row.key_source)}
                  </span>
                </td>
                <td className="px-3 py-2 text-right align-middle tabular-nums">
                  {formatNumber(row.model_steps)}
                </td>
                <td className="px-3 py-2 text-right align-middle tabular-nums">
                  {formatNumber(row.provider_cache_write_tokens)}
                </td>
                <td className="px-3 py-2 text-right align-middle tabular-nums">
                  {row.provider_spend_usd === null ? "—" : formatUsd(spend)}
                </td>
                <td className="px-3 py-2 text-right align-middle tabular-nums text-muted-foreground">
                  {totalSpend > 0 ? formatPercent(spend / totalSpend) : "—"}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </Panel>
  );
}
