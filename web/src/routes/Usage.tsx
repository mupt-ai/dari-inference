import { useEffect, useState } from "react";
import { useOutletContext } from "react-router-dom";

import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { getOrganizationUsage, type OrganizationUsage } from "@/lib/usage";
import type { AppContext } from "@/routes/AppLayout";

export default function Usage() {
  const ctx = useOutletContext<AppContext>();
  const [usage, setUsage] = useState<OrganizationUsage | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setUsage(null);
    setError(null);
    getOrganizationUsage(ctx.currentOrg.id)
      .then((u) => {
        if (!cancelled) setUsage(u);
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [ctx.currentOrg.id]);

  const granted = usage ? moneyValue(usage.credit_granted_usd) : 0;
  const spent = usage ? moneyValue(usage.credit_used_usd) : 0;
  const remaining = usage ? moneyValue(usage.credit_remaining_usd) : 0;
  const llmSpent = usage ? moneyValue(usage.llm.total_cost_usd) : 0;
  const sandboxSpent = usage ? moneyValue(usage.sandbox.total_cost_usd) : 0;
  const usedPct =
    granted > 0 ? Math.min(100, Math.max(0, (spent / granted) * 100)) : 0;
  const exhausted = usage?.credit_exhausted ?? false;

  return (
    <div className="px-6 py-6">
      <div className="mb-6">
        <h1 className="text-xl font-medium">Usage</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Spend and remaining credit for {ctx.currentOrg.name}.
        </p>
      </div>

      {error && (
        <div className="mb-6 border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {error}
        </div>
      )}

      {usage === null && !error ? (
        <div className="text-sm text-muted-foreground">loading…</div>
      ) : usage ? (
        <div className="flex flex-col gap-6">
          <Card className={exhausted ? "border-destructive/50" : ""}>
            <CardHeader>
              <CardTitle>Credit balance</CardTitle>
              <CardDescription>
                {ctx.currentOrg.is_personal
                  ? `Personal organizations start with ${formatUsd(granted)} in trial credits.`
                  : "Trial credits are only automatically granted to personal organizations."}
              </CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-4">
              <div className="flex items-baseline justify-between">
                <span className="text-3xl font-medium tracking-tight">
                  {formatUsd(remaining)}
                </span>
                <span className="text-xs text-muted-foreground">
                  remaining of {formatUsd(granted)} granted
                </span>
              </div>
              <div className="h-2 w-full overflow-hidden rounded-full bg-muted">
                <div
                  className={exhausted ? "h-full bg-destructive" : "h-full bg-brand"}
                  style={{ width: `${usedPct}%` }}
                />
              </div>
              <div className="text-xs text-muted-foreground">
                {formatUsd(spent)} spent ({usedPct.toFixed(1)}%)
                {usage.next_credit_expiration_at
                  ? ` · expires ${formatDate(usage.next_credit_expiration_at)}`
                  : ""}
              </div>
              {exhausted && (
                <div className="border border-destructive/50 bg-destructive/10 p-3 text-xs text-destructive-foreground">
                  Your organization is out of credit. New messages will be
                  rejected until more credit is added.
                </div>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Breakdown</CardTitle>
              <CardDescription>Spend grouped by source.</CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-2 text-xs text-muted-foreground">
              <div className="flex justify-between">
                <span className="uppercase tracking-widest">LLM</span>
                <span className="text-foreground">{formatUsd(llmSpent, 4)}</span>
              </div>
              <div className="flex justify-between">
                <span className="uppercase tracking-widest">Sandbox</span>
                <span className="text-foreground">
                  {formatUsd(sandboxSpent, 4)}
                </span>
              </div>
              <div className="flex justify-between">
                <span className="uppercase tracking-widest">Events</span>
                <span className="text-foreground">
                  {usage.event_count.toLocaleString()}
                </span>
              </div>
            </CardContent>
          </Card>
        </div>
      ) : null}
    </div>
  );
}

function moneyValue(value: string | number | null | undefined): number {
  const parsed = Number(value ?? 0);
  return Number.isFinite(parsed) ? parsed : 0;
}

function formatUsd(value: number, maximumFractionDigits = 2): string {
  return value.toLocaleString(undefined, {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: 2,
    maximumFractionDigits,
  });
}

function formatDate(value: string): string {
  return new Date(value).toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}
