import { useCallback, useEffect, useState, type ReactNode } from "react";
import { Check, Copy, KeyRound, Plus, X } from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { HelpTooltip } from "@/components/EvalFormSections";
import { Input } from "@/components/ui/input";
import { SUBSCRIPTION_PROVIDERS } from "@/components/SubscriptionConnectDialog";
import { SubscriptionLogo } from "@/components/SubscriptionLogo";
import type { LinkConnection, LinkUsage } from "@/lib/link";
import { cn, copyTextToClipboard, errorMessage, formatUsd } from "@/lib/utils";
import { providerLabel } from "@/routes/routerModels";

export const count = new Intl.NumberFormat("en-US");
export const compact = new Intl.NumberFormat("en-US", {
  notation: "compact",
  maximumFractionDigits: 1,
});

// Loads `load` whenever its dependencies change, ignoring answers that arrive
// after a newer load started.
export function useLoad<T>(load: () => Promise<T>, deps: unknown[]) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  useEffect(() => {
    let cancelled = false;
    setError(null);
    load().then(
      (result) => {
        if (!cancelled) setData(result);
      },
      (reason: unknown) => {
        if (!cancelled) setError(errorMessage(reason));
      },
    );
    return () => {
      cancelled = true;
    };
  }, [...deps, version]);
  const reload = useCallback(() => setVersion((v) => v + 1), []);
  return { data, error, reload };
}

export function PageTitle({
  children,
  action,
}: {
  children: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="mb-6 flex min-h-8 items-center justify-between gap-4">
      <h1 className="min-w-0 truncate text-xl font-medium">{children}</h1>
      {action}
    </div>
  );
}

export function ErrorNotice({ children }: { children: ReactNode }) {
  return (
    <div className="rounded-md border border-destructive/50 bg-destructive/10 p-3 text-sm">
      {children}
    </div>
  );
}

export function Loading() {
  return <div className="text-sm text-muted-foreground">Loading…</div>;
}

export function CopyButton({
  value,
  label,
  className,
}: {
  value: string;
  label: string;
  className?: string;
}) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      aria-label={`Copy ${label}`}
      onClick={async () => {
        if (await copyTextToClipboard(value)) {
          setCopied(true);
          window.setTimeout(() => setCopied(false), 2000);
        }
      }}
      className={cn(
        "inline-flex size-8 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
        className,
      )}
    >
      {copied ? (
        <Check className="size-4 text-brand" aria-hidden="true" />
      ) : (
        <Copy className="size-4" aria-hidden="true" />
      )}
      <span role="status" className="sr-only">
        {copied ? "Copied To Clipboard" : ""}
      </span>
    </button>
  );
}

export function CodeBlock({
  code,
  label,
  wrap = false,
}: {
  code: string;
  label: string;
  // For prose, which wraps; code scrolls sideways instead.
  wrap?: boolean;
}) {
  return (
    <div className="relative">
      <pre
        className={cn(
          "rounded-lg border border-border bg-foreground/[0.03] py-3 pl-3.5 pr-12 font-mono text-xs leading-5 text-foreground [tab-size:4]",
          wrap ? "whitespace-pre-wrap break-words" : "overflow-x-auto",
        )}
      >
        {code}
      </pre>
      <CopyButton value={code} label={label} className="absolute right-1.5 top-1.5" />
    </div>
  );
}

// A value to copy, such as a client id, in a read-only field.
export function CopyField({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex min-w-0 items-center gap-1 rounded-md border border-input bg-background py-0.5 pl-3 pr-0.5">
      <code
        aria-label={label}
        className="min-w-0 flex-1 truncate font-mono text-xs text-foreground"
      >
        {value}
      </code>
      <CopyButton value={value} label={label} />
    </div>
  );
}

export function Panel({
  title,
  help,
  action,
  children,
  className,
}: {
  title: ReactNode;
  help?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={cn("min-w-0 border border-border bg-card", className)}>
      <div className="flex min-h-12 flex-wrap items-center justify-between gap-x-4 gap-y-2 px-4 py-2">
        <h2 className="inline-flex items-center gap-1.5 text-sm font-medium">
          {title}
          {help ? (
            <HelpTooltip label={`About ${typeof title === "string" ? title : "This"}`}>
              {help}
            </HelpTooltip>
          ) : null}
        </h2>
        {action}
      </div>
      <div className="border-t border-border">{children}</div>
    </section>
  );
}

// Label-and-value rows inside a panel, each the same height.
export function Rows({ children }: { children: ReactNode }) {
  return <dl className="px-4 text-sm">{children}</dl>;
}

export function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex min-h-11 items-center justify-between gap-4 border-b border-border py-1.5 last:border-b-0">
      <dt className="shrink-0 text-faint">{label}</dt>
      <dd className="min-w-0 text-right">{children}</dd>
    </div>
  );
}

export type Tile = { label: string; value: string; detail?: string; title?: string };

export function Tiles({ tiles }: { tiles: Tile[] }) {
  return (
    <dl className="grid grid-cols-2 gap-px border border-border bg-border lg:grid-cols-4">
      {tiles.map((tile) => (
        <div key={tile.label} className="min-w-0 bg-card px-4 py-3">
          <dt className="text-xs text-muted-foreground">{tile.label}</dt>
          <dd
            className="mt-1.5 truncate text-2xl font-medium tabular-nums tracking-[-0.03em]"
            title={tile.title}
          >
            {tile.value}
          </dd>
          {tile.detail ? (
            <div className="mt-1 truncate text-xs text-muted-foreground">
              {tile.detail}
            </div>
          ) : null}
        </div>
      ))}
    </dl>
  );
}

// What the usage tiles say for a set of requests.
export function usageTiles(usage: LinkUsage): Tile[] {
  return [
    {
      label: "Requests",
      value: count.format(usage.total.requests),
      detail: "Last 30 days",
    },
    {
      label: "Tokens",
      value: compact.format(usage.total.tokens),
      title: count.format(usage.total.tokens),
      detail: "Last 30 days",
    },
    {
      label: "API Value",
      value: formatUsd(usage.total.cost_usd),
      detail: "Paid by users' plans",
    },
  ];
}

type Metric = "requests" | "tokens" | "users";

const METRICS: { value: Metric; label: string }[] = [
  { value: "requests", label: "Requests" },
  { value: "tokens", label: "Tokens" },
  { value: "users", label: "Users" },
];

const day = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
  timeZone: "UTC",
});

function dayLabel(iso: string): string {
  return day.format(new Date(`${iso}T00:00:00Z`));
}

// Requests, tokens, or active users on each of the last 30 days.
export function UsageChart({
  usage,
  users = true,
}: {
  usage: LinkUsage;
  // Whether the users metric means anything: not for one user.
  users?: boolean;
}) {
  const [metric, setMetric] = useState<Metric>("requests");
  const metrics = users ? METRICS : METRICS.filter((m) => m.value !== "users");
  const rows = usage.days.map((d) => ({
    label: dayLabel(d.day),
    value: d[metric],
  }));
  const format = metric === "tokens" ? compact.format : count.format;
  return (
    <Panel
      title="Usage"
      help="Each UTC day of the last 30. Users counts the connections that sent a request that day."
      action={
        <div
          role="group"
          aria-label="Chart Metric"
          className="inline-flex divide-x divide-border overflow-hidden rounded-md border border-input text-[13px]"
        >
          {metrics.map((m) => (
            <button
              key={m.value}
              type="button"
              aria-pressed={metric === m.value}
              onClick={() => setMetric(m.value)}
              className={cn(
                "px-2.5 py-1 transition-colors",
                metric === m.value
                  ? "bg-foreground text-background"
                  : "text-muted-foreground hover:bg-accent hover:text-foreground",
              )}
            >
              {m.label}
            </button>
          ))}
        </div>
      }
    >
      <div className="h-64 px-2 pb-2 pt-4">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={rows} margin={{ top: 4, right: 8, bottom: 0, left: 0 }}>
            <CartesianGrid
              stroke="hsl(var(--border))"
              vertical={false}
            />
            <XAxis
              dataKey="label"
              tick={{ fill: "hsl(var(--faint))", fontSize: 11 }}
              tickLine={false}
              axisLine={false}
              interval={6}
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
              content={({ active, payload, label }) =>
                active && payload?.length ? (
                  <div className="rounded-lg border border-border bg-popover p-3 text-xs shadow-lg shadow-black/40">
                    <div className="text-muted-foreground">{label}</div>
                    <div className="mt-1 font-medium tabular-nums">
                      {format(Number(payload[0].value))}{" "}
                      {METRICS.find((m) => m.value === metric)!.label}
                    </div>
                  </div>
                ) : null
              }
            />
            <Bar dataKey="value" fill="var(--chart-1)" maxBarSize={24} />
          </BarChart>
        </ResponsiveContainer>
      </div>
    </Panel>
  );
}

type Plan = LinkConnection["plans"][number];

// What a user calls a connected plan: the subscription, or a provider's key.
export function planTitle(plan: Plan): string {
  return plan.kind === "api_key"
    ? `${providerLabel(plan.provider)} Key`
    : SUBSCRIPTION_PROVIDERS.find((config) => config.provider === plan.kind)
        ?.title ?? plan.kind;
}

export function PlanIcon({ plan }: { plan: Plan }) {
  const subscription = SUBSCRIPTION_PROVIDERS.find(
    (config) => config.provider === plan.kind,
  );
  return subscription ? (
    <SubscriptionLogo provider={subscription.provider} className="size-3.5" />
  ) : (
    <KeyRound className="size-3.5 shrink-0" aria-hidden="true" />
  );
}

export function PlanChip({ plan }: { plan: Plan }) {
  return (
    <span
      title={plan.label ?? undefined}
      className="inline-flex h-6 items-center gap-1.5 whitespace-nowrap rounded-sm bg-foreground/[0.07] px-1.5 text-xs text-muted-foreground"
    >
      <PlanIcon plan={plan} />
      {planTitle(plan)}
    </span>
  );
}

// Redirect URIs as typed: each trimmed, blanks and repeats dropped.
export function cleanRedirectUris(uris: string[]): string[] {
  return [...new Set(uris.map((uri) => uri.trim()).filter(Boolean))];
}

// One input per redirect URI, with a way to add and remove them.
export function RedirectUriInputs({
  value,
  onChange,
  disabled,
  placeholder,
}: {
  value: string[];
  onChange: (value: string[]) => void;
  disabled?: boolean;
  placeholder: string;
}) {
  return (
    <div className="flex flex-col gap-2">
      {value.map((uri, index) => (
        <div key={index} className="flex items-center gap-2">
          <Input
            aria-label={`Redirect URI ${index + 1}`}
            value={uri}
            disabled={disabled}
            spellCheck={false}
            placeholder={placeholder}
            className="font-mono text-xs md:text-xs"
            onChange={(event) =>
              onChange(value.map((item, i) => (i === index ? event.target.value : item)))
            }
          />
          {value.length > 1 ? (
            <button
              type="button"
              aria-label={`Remove Redirect URI ${index + 1}`}
              disabled={disabled}
              onClick={() => onChange(value.filter((_, i) => i !== index))}
              className="inline-flex size-8 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground disabled:opacity-50"
            >
              <X className="size-4" aria-hidden="true" />
            </button>
          ) : null}
        </div>
      ))}
      <button
        type="button"
        disabled={disabled}
        onClick={() => onChange([...value, ""])}
        className="inline-flex h-8 items-center gap-1.5 self-start rounded-md px-2 text-[13px] text-muted-foreground hover:bg-accent hover:text-foreground disabled:opacity-50"
      >
        <Plus className="size-3.5" aria-hidden="true" />
        Add Redirect URI
      </button>
    </div>
  );
}
