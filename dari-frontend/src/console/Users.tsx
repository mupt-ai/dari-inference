import { useEffect, useState } from "react";
import { Link, useOutletContext } from "react-router-dom";

import { HelpTooltip } from "@/components/EvalFormSections";
import { SUBSCRIPTION_PROVIDERS } from "@/components/SubscriptionConnectDialog";
import { Button } from "@/components/ui/button";
import {
  listLinkConnections,
  type LinkConnection,
  type LinkConnectionsPage,
} from "@/lib/link";
import { errorMessage, formatDate } from "@/lib/utils";
import type { AppContext } from "@/routes/AppLayout";
import { providerLabel } from "@/routes/routerModels";

const count = new Intl.NumberFormat("en-US");
const compact = new Intl.NumberFormat("en-US", {
  notation: "compact",
  maximumFractionDigits: 1,
});

// What the app calls a connected plan: the subscription, or the provider of a key.
function planTitle(plan: LinkConnection["plans"][number]): string {
  return plan.kind === "api_key"
    ? providerLabel(plan.provider)
    : SUBSCRIPTION_PROVIDERS.find((config) => config.provider === plan.kind)?.title ?? plan.kind;
}

/**
 * The users who connected to the organization's apps: what each connected and
 * has used. A user is their connection; the console never learns who they are
 * beyond what their app already sees.
 */
export default function Users() {
  const { currentOrg } = useOutletContext<AppContext>();
  const canSee = currentOrg.role !== "member";
  const [page, setPage] = useState<LinkConnectionsPage | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setPage(null);
    setError(null);
    if (!canSee) return;
    let cancelled = false;
    listLinkConnections(currentOrg.id).then(
      (result) => {
        if (!cancelled) setPage(result);
      },
      (reason: unknown) => {
        if (!cancelled) setError(errorMessage(reason));
      },
    );
    return () => {
      cancelled = true;
    };
  }, [currentOrg.id, canSee]);

  return (
    <div className="px-6 py-6">
      <h1 className="mb-6 text-xl font-medium">Users</h1>
      {!canSee ? (
        <p className="text-sm text-muted-foreground">
          Only organization owners and admins can see an app's users.
        </p>
      ) : error ? (
        <div className="rounded-md border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {error}
        </div>
      ) : page === null ? (
        <div className="text-sm text-muted-foreground">Loading…</div>
      ) : page.connections.length === 0 ? (
        <div className="border border-border bg-card p-4">
          <h2 className="text-sm font-medium">No Users Yet</h2>
          <p className="mt-1 text-sm text-muted-foreground">
            A user appears here once they connect a plan to one of your apps.
          </p>
          <Button asChild size="sm" className="mt-4">
            <Link to="/overview">Overview</Link>
          </Button>
        </div>
      ) : (
        <div className="flex flex-col gap-4">
          <Totals page={page} />
          <UsersTable connections={page.connections} />
          {page.total > page.connections.length ? (
            <p className="text-xs text-muted-foreground">
              Showing the newest {count.format(page.connections.length)} of{" "}
              {count.format(page.total)} users.
            </p>
          ) : null}
        </div>
      )}
    </div>
  );
}

// Over every live connection, not only the rows shown.
function Totals({ page }: { page: LinkConnectionsPage }) {
  const tiles = [
    { label: "Users", value: count.format(page.total) },
    { label: "Requests", value: count.format(page.requests) },
    { label: "Tokens", value: compact.format(page.tokens) },
  ];
  return (
    <dl className="grid gap-px border border-border bg-border sm:grid-cols-3">
      {tiles.map((tile) => (
        <div key={tile.label} className="min-w-0 bg-card px-4 py-3">
          <dt className="text-xs text-muted-foreground">{tile.label}</dt>
          <dd className="mt-1.5 text-2xl font-medium tabular-nums tracking-[-0.03em]">
            {tile.value}
          </dd>
        </div>
      ))}
    </dl>
  );
}

function UsersTable({ connections }: { connections: LinkConnection[] }) {
  return (
    <div className="overflow-x-auto border border-border bg-card">
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-border text-left text-xs font-medium text-faint">
            <th scope="col" className="px-3 py-2 font-medium">
              <span className="inline-flex items-center gap-1.5">
                User
                <HelpTooltip label="About Users" compact>
                  A user is named by their connection, the grant id your app
                  also holds. Dari does not share who they are.
                </HelpTooltip>
              </span>
            </th>
            <th scope="col" className="px-3 py-2 font-medium">
              App
            </th>
            <th scope="col" className="px-3 py-2 font-medium">
              Connected Plans
            </th>
            <th scope="col" className="px-3 py-2 text-right font-medium">
              Requests
            </th>
            <th scope="col" className="px-3 py-2 text-right font-medium">
              Tokens
            </th>
            <th scope="col" className="px-3 py-2 font-medium">
              Last Used
            </th>
            <th scope="col" className="px-3 py-2 font-medium">
              Connected
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {connections.map((connection) => (
            <tr key={connection.grant_id}>
              <td className="px-3 py-2">
                <code className="font-mono text-xs text-muted-foreground">
                  {connection.grant_id}
                </code>
              </td>
              <td className="px-3 py-2 font-medium">{connection.app_name}</td>
              <td className="px-3 py-2">
                {connection.plans.length === 0 ? (
                  <span className="text-muted-foreground">None</span>
                ) : (
                  connection.plans.map((plan, index) => (
                    <div key={index} className="flex items-baseline gap-2">
                      <span>{planTitle(plan)}</span>
                      {plan.label ? (
                        <span className="truncate text-xs text-muted-foreground">
                          {plan.label}
                        </span>
                      ) : null}
                    </div>
                  ))
                )}
              </td>
              <td className="px-3 py-2 text-right tabular-nums">
                {count.format(connection.requests)}
              </td>
              <td
                className="px-3 py-2 text-right tabular-nums"
                title={count.format(connection.tokens)}
              >
                {compact.format(connection.tokens)}
              </td>
              <td className="px-3 py-2 text-muted-foreground">
                {connection.last_used_at
                  ? formatDate(connection.last_used_at)
                  : "Never"}
              </td>
              <td className="px-3 py-2 text-muted-foreground">
                {formatDate(connection.connected_at)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
