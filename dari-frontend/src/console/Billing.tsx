import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { useConsole } from "@/console/ConsoleShell";
import {
  ErrorNotice,
  Loading,
  PageTitle,
  Panel,
  Row,
  Rows,
  compact,
  count,
  useLoad,
} from "@/console/parts";
import {
  getLinkBilling,
  setLinkBillingCanceled,
  startLinkBillingCheckout,
  type LinkBilling,
} from "@/lib/link";
import { cn, errorMessage, formatUsd } from "@/lib/utils";

// How long to wait for Stripe's webhook after Checkout returns.
const CHECKOUT_POLLS = 10;
const CHECKOUT_POLL_MS = 1500;

// Billing periods are counted in UTC, so their dates are shown in UTC.
function billingDate(iso: string): string {
  return new Date(iso).toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}

function statusLabel(status: string): string {
  return status
    .split("_")
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(" ");
}

function Figure({
  label,
  value,
  className,
}: {
  label: string;
  value: string;
  className?: string;
}) {
  return (
    <div className={cn("min-w-0", className)}>
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="mt-1.5 text-2xl font-medium tabular-nums tracking-[-0.03em]">
        {value}
      </dd>
    </div>
  );
}

// This period's users against the free ones, and what the rest cost.
function ThisPeriod({ billing }: { billing: LinkBilling }) {
  const free = billing.free_users;
  const used = Math.min(billing.users, free);
  const billed = billing.users - used;
  return (
    <div className="space-y-4 p-4">
      <dl className="flex items-end justify-between gap-4">
        <Figure label="Users" value={count.format(billing.users)} />
        <Figure
          label="Estimated Bill"
          value={formatUsd(billing.estimated_usd)}
          className="text-right"
        />
      </dl>
      <div>
        <span
          role="meter"
          aria-label="Free Users Used"
          aria-valuemin={0}
          aria-valuemax={free}
          aria-valuenow={used}
          className="block h-1.5 w-full overflow-hidden rounded-full bg-foreground/10"
        >
          <span
            className="block h-full rounded-full bg-brand"
            style={{ width: `${free > 0 ? (used / free) * 100 : 100}%` }}
          />
        </span>
        <div className="mt-2 flex justify-between gap-4 text-xs tabular-nums text-muted-foreground">
          <span>
            {count.format(used)} of {count.format(free)} free users
          </span>
          <span>
            {billed > 0
              ? `${count.format(billed)} billed`
              : `${count.format(free - used)} left`}
          </span>
        </div>
      </div>
    </div>
  );
}

const monthLabel = new Intl.DateTimeFormat("en-US", {
  month: "short",
  timeZone: "UTC",
});
const monthName = new Intl.DateTimeFormat("en-US", {
  month: "long",
  year: "numeric",
  timeZone: "UTC",
});

const SERIES = [
  { key: "free", label: "Free", color: "var(--chart-1)" },
  { key: "billed", label: "Billed", color: "var(--chart-2)" },
] as const;

// Each recent month's users, the free ones and the billed ones.
function UsersByMonth({ billing }: { billing: LinkBilling }) {
  const rows = billing.months.map(({ month, users }) => {
    const date = new Date(`${month}T00:00:00Z`);
    const free = Math.min(users, billing.free_users);
    return {
      label: monthLabel.format(date),
      name: monthName.format(date),
      users,
      free,
      billed: users - free,
    };
  });
  return (
    <Panel
      title="Users By Month"
      help="Users connected to any of the organization's projects at any point in each UTC calendar month. A subscription's periods start on the day the card was added, so its invoices can differ slightly."
      action={
        <div className="flex items-center gap-3 text-xs text-muted-foreground">
          {SERIES.map((series) => (
            <span key={series.key} className="inline-flex items-center gap-1.5">
              <span
                className="size-2 rounded-full"
                style={{ background: series.color }}
                aria-hidden="true"
              />
              {series.label}
            </span>
          ))}
        </div>
      }
    >
      <div className="h-56 px-2 pb-2 pt-4">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={rows} margin={{ top: 4, right: 8, bottom: 0, left: 0 }}>
            <CartesianGrid stroke="hsl(var(--border))" vertical={false} />
            <XAxis
              dataKey="label"
              tick={{ fill: "hsl(var(--faint))", fontSize: 11 }}
              tickLine={false}
              axisLine={false}
            />
            <YAxis
              tick={{ fill: "hsl(var(--faint))", fontSize: 11 }}
              tickLine={false}
              axisLine={false}
              width={44}
              allowDecimals={false}
              tickFormatter={(value: number) => compact.format(value)}
            />
            <Tooltip
              cursor={{ fill: "hsl(var(--foreground) / 0.05)" }}
              content={({ active, payload }) => {
                const row = active ? payload?.[0]?.payload : null;
                return row ? (
                  <div className="rounded-lg border border-border bg-popover p-3 text-xs shadow-lg shadow-black/40">
                    <div className="text-muted-foreground">{row.name}</div>
                    <div className="mt-1 font-medium tabular-nums">
                      {count.format(row.users)} Users
                    </div>
                    {row.billed > 0 ? (
                      <div className="mt-0.5 tabular-nums text-muted-foreground">
                        {count.format(row.billed)} Billed
                      </div>
                    ) : null}
                  </div>
                ) : null;
              }}
            />
            {SERIES.map((series) => (
              <Bar
                key={series.key}
                dataKey={series.key}
                stackId="users"
                fill={series.color}
                stroke="hsl(var(--card))"
                strokeWidth={1}
                maxBarSize={32}
              />
            ))}
          </BarChart>
        </ResponsiveContainer>
      </div>
    </Panel>
  );
}

/**
 * What the organization pays for Dari Link, shown in each of its projects:
 * each user connected to its apps in a month beyond the free ones, once
 * however many plans or accounts they connected.
 */
export default function Billing() {
  const { currentOrg } = useConsole();
  const [params, setParams] = useSearchParams();
  const returning = params.get("checkout") === "done";
  const { data, error, reload } = useLoad(
    () => getLinkBilling(currentOrg.id),
    [currentOrg.id],
  );
  const [billing, setBilling] = useState<LinkBilling | null>(null);
  const [polls, setPolls] = useState(0);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [confirmingCancel, setConfirmingCancel] = useState(false);

  useEffect(() => setBilling(data), [data]);

  // Back from Checkout: the subscription lands once Stripe's webhook does.
  useEffect(() => {
    if (!returning || data === null) return;
    if (data.subscription !== null || polls >= CHECKOUT_POLLS) {
      setParams({}, { replace: true });
      return;
    }
    const timer = window.setTimeout(() => {
      setPolls((n) => n + 1);
      reload();
    }, CHECKOUT_POLL_MS);
    return () => window.clearTimeout(timer);
  }, [returning, data, polls, reload, setParams]);

  async function addCard() {
    setBusy(true);
    setActionError(null);
    try {
      const page = `${window.location.origin}${window.location.pathname}`;
      window.location.assign(
        await startLinkBillingCheckout(currentOrg.id, {
          successUrl: `${page}?checkout=done`,
          cancelUrl: page,
        }),
      );
    } catch (reason) {
      setActionError(errorMessage(reason));
      setBusy(false);
    }
  }

  async function setCanceled(canceled: boolean) {
    setBusy(true);
    setActionError(null);
    try {
      setBilling(await setLinkBillingCanceled(currentOrg.id, canceled));
      setConfirmingCancel(false);
    } catch (reason) {
      setActionError(errorMessage(reason));
    } finally {
      setBusy(false);
    }
  }

  const subscription = billing?.subscription ?? null;
  const periodEnd = subscription?.current_period_end ?? null;

  return (
    <>
      <PageTitle
        action={
          billing && !subscription ? (
            <Button size="sm" onClick={addCard} disabled={busy || returning}>
              {returning ? "Confirming…" : busy ? "Opening Stripe…" : "Add Card"}
            </Button>
          ) : null
        }
      >
        Billing
      </PageTitle>
      {error ? (
        <ErrorNotice>{error}</ErrorNotice>
      ) : billing === null ? (
        <Loading />
      ) : (
        <div className="flex flex-col gap-4">
          {actionError ? <ErrorNotice>{actionError}</ErrorNotice> : null}
          <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
            <Panel
              title={subscription ? "This Period" : "This Month"}
              help={`Users connected to any of ${currentOrg.name}'s projects at any point in this period. Each counts once, however many plans or accounts they connect.`}
              action={
                <span className="text-xs text-faint">
                  Since {billingDate(billing.since)}
                </span>
              }
            >
              <ThisPeriod billing={billing} />
            </Panel>
            <Panel
              title="Plan"
              help="Billing covers every project in the organization. Users who disconnect still count for the months they were connected."
              action={
                subscription ? (
                  subscription.cancel_at_period_end ? (
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={busy}
                      onClick={() => setCanceled(false)}
                    >
                      Keep Billing
                    </Button>
                  ) : (
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={busy}
                      onClick={() => setConfirmingCancel(true)}
                    >
                      Cancel
                    </Button>
                  )
                ) : null
              }
            >
              <Rows>
                <Row label="Free">
                  {count.format(billing.free_users)} users a month
                </Row>
                <Row label="Then">
                  {formatUsd(billing.price_per_user_usd, 4)} per user a month
                </Row>
                <Row label="Status">
                  {subscription
                    ? subscription.cancel_at_period_end
                      ? "Canceling"
                      : statusLabel(subscription.status)
                    : "No Card On File"}
                </Row>
                {periodEnd ? (
                  <Row
                    label={
                      subscription?.cancel_at_period_end ? "Billing Ends" : "Next Invoice"
                    }
                  >
                    {billingDate(periodEnd)}
                  </Row>
                ) : null}
              </Rows>
            </Panel>
          </div>
          <UsersByMonth billing={billing} />
        </div>
      )}
      <ConfirmDialog
        open={confirmingCancel}
        onOpenChange={setConfirmingCancel}
        title="Cancel Billing"
        description={
          periodEnd
            ? `Billing ends on ${billingDate(periodEnd)}, with a last invoice for this period's users.`
            : "Billing ends with this period, with a last invoice for its users."
        }
        confirmLabel="Cancel Billing"
        cancelLabel="Keep Billing"
        variant="destructive"
        confirming={busy}
        onConfirm={() => setCanceled(true)}
        error={actionError}
      />
    </>
  );
}
