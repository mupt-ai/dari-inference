import { Link, useParams } from "react-router-dom";
import { ChevronLeft } from "lucide-react";

import { useProject } from "@/console/ConsoleShell";
import { ModelsPanel } from "@/console/Overview";
import {
  CopyButton,
  ErrorNotice,
  Loading,
  Panel,
  PlanIcon,
  Row,
  Rows,
  Tiles,
  UsageChart,
  compact,
  count,
  planTitle,
  usageTiles,
  useLoad,
} from "@/console/parts";
import { getLinkConnection, type LinkConnectionDetail } from "@/lib/link";
import { formatDateTime, formatUsd } from "@/lib/utils";

// "1M tokens per 5 hours", as a user set their budget.
function budgetWindow(window: { window_minutes: number; max_tokens: number }): string {
  const minutes = window.window_minutes;
  const span =
    minutes % 10080 === 0
      ? `${minutes / 10080} ${minutes === 10080 ? "week" : "weeks"}`
      : minutes % 60 === 0
        ? `${minutes / 60} ${minutes === 60 ? "hour" : "hours"}`
        : `${minutes} minutes`;
  return `${compact.format(window.max_tokens)} tokens per ${span}`;
}

/** One user of the project: what they share, their limits, and their usage. */
export default function UserDetail() {
  const { currentOrg, project } = useProject();
  const { grantId = "" } = useParams();
  const { data: user, error } = useLoad(
    () => getLinkConnection(currentOrg.id, grantId),
    [currentOrg.id, grantId],
  );
  const back = `/projects/${project.client_id}/users`;

  return (
    <>
      <Link
        to={back}
        className="-ml-1 mb-3 inline-flex items-center gap-1 rounded-md px-1 text-[13px] text-muted-foreground hover:text-foreground"
      >
        <ChevronLeft className="size-3.5" aria-hidden="true" />
        Users
      </Link>
      <div className="mb-6 flex min-w-0 items-center gap-1">
        <h1 className="min-w-0 truncate font-mono text-xl font-medium tracking-normal">
          {grantId}
        </h1>
        <CopyButton value={grantId} label="User ID" />
      </div>
      {error ? (
        <ErrorNotice>{error}</ErrorNotice>
      ) : user === null ? (
        <Loading />
      ) : (
        <div className="flex flex-col gap-4">
          <Tiles
            tiles={[
              ...usageTiles(user.usage),
              {
                label: "Last Used",
                value: user.last_used_at
                  ? new Date(user.last_used_at).toLocaleDateString(undefined, {
                      month: "short",
                      day: "numeric",
                    })
                  : "Never",
                detail: user.last_used_at
                  ? new Date(user.last_used_at).toLocaleTimeString(undefined, {
                      hour: "numeric",
                      minute: "2-digit",
                    })
                  : undefined,
              },
            ]}
          />
          <UsageChart usage={user.usage} users={false} />
          <PlansPanel user={user} />
          <div className="grid gap-4 lg:grid-cols-2">
            <ModelsPanel usage={user.usage} />
            <Panel title="Connection">
              <Rows>
                <Row label="Connected">{formatDateTime(user.connected_at)}</Row>
                <Row label="All-Time Requests">
                  <span className="tabular-nums">{count.format(user.requests)}</span>
                </Row>
                <Row label="All-Time Tokens">
                  <span className="tabular-nums">{count.format(user.tokens)}</span>
                </Row>
                <Row label="Budget">
                  {user.budget?.length ? (
                    <span className="flex flex-col items-end">
                      {user.budget.map((window) => (
                        <span key={window.window_minutes}>{budgetWindow(window)}</span>
                      ))}
                    </span>
                  ) : (
                    <span className="text-muted-foreground">None</span>
                  )}
                </Row>
              </Rows>
            </Panel>
          </div>
        </div>
      )}
    </>
  );
}

function PlansPanel({ user }: { user: LinkConnectionDetail }) {
  return (
    <Panel
      title="Connected Plans"
      help="The subscriptions and API keys this user shares with your app, what each served over the last 30 days, and the monthly limit the user set on it."
    >
      {user.plans.length === 0 ? (
        <p className="px-4 py-3 text-sm text-muted-foreground">
          This user shares no plans right now.
        </p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-border text-left text-xs text-faint">
                <th scope="col" className="px-4 py-2 font-medium">
                  Plan
                </th>
                <th scope="col" className="px-3 py-2 text-right font-medium">
                  Requests
                </th>
                <th scope="col" className="hidden px-3 py-2 text-right font-medium sm:table-cell">
                  Tokens
                </th>
                <th scope="col" className="hidden px-3 py-2 text-right font-medium sm:table-cell">
                  API Value
                </th>
                <th scope="col" className="px-4 py-2 text-right font-medium">
                  Limit
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {user.plans.map((plan, index) => (
                <tr key={index}>
                  <td className="px-4 py-2.5">
                    <div className="flex items-center gap-2.5">
                      <span className="inline-flex size-7 shrink-0 items-center justify-center rounded-sm bg-foreground/[0.07] text-muted-foreground">
                        <PlanIcon plan={plan} />
                      </span>
                      <div className="min-w-0">
                        <div className="truncate">{planTitle(plan)}</div>
                        {plan.label ? (
                          <div className="truncate text-xs text-muted-foreground">
                            {plan.label}
                          </div>
                        ) : null}
                      </div>
                    </div>
                  </td>
                  <td className="px-3 py-2 text-right tabular-nums">
                    {count.format(plan.usage.requests)}
                  </td>
                  <td
                    className="hidden px-3 py-2 text-right tabular-nums sm:table-cell"
                    title={count.format(plan.usage.tokens)}
                  >
                    {compact.format(plan.usage.tokens)}
                  </td>
                  <td className="hidden px-3 py-2 text-right tabular-nums sm:table-cell">
                    {formatUsd(plan.usage.cost_usd)}
                  </td>
                  <td className="px-4 py-2 text-right tabular-nums text-muted-foreground">
                    {plan.limit_percent !== null
                      ? `${count.format(plan.limit_percent)}% Of Plan`
                      : plan.monthly_limit_usd !== null
                        ? `${formatUsd(plan.monthly_limit_usd)} A Month`
                        : "None"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}
