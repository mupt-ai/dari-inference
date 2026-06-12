import { FormEvent, useEffect, useState, type ReactNode } from "react";
import { useOutletContext } from "react-router-dom";
import {
  ArrowRightLeft,
  Bot,
  Building2,
  Plus,
  Search,
  Sliders,
  Users,
  X,
} from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import {
  getAdminOrganizationDetail,
  grantAdminCredits,
  searchAdminOrganizations,
  updateAdminOrganizationLimits,
  type AdminOrganizationDetail,
  type AdminOrganizationSummary,
} from "@/lib/admin";
import { formatUsd } from "@/lib/utils";
import type { AppContext } from "@/routes/AppLayout";

type GrantTarget = { id: string; name: string };
type LimitTarget = { id: string; name: string; concurrencyLimit: number };

export default function Admin() {
  const ctx = useOutletContext<AppContext>();
  const [query, setQuery] = useState("");
  const [includeDeleted, setIncludeDeleted] = useState(false);
  const [results, setResults] = useState<AdminOrganizationSummary[]>([]);
  const [detail, setDetail] = useState<AdminOrganizationDetail | null>(null);
  const [searching, setSearching] = useState(false);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [hasSearched, setHasSearched] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [grantOpen, setGrantOpen] = useState(false);
  const [limitOpen, setLimitOpen] = useState(false);
  const [switchingOrgId, setSwitchingOrgId] = useState<string | null>(null);


  useEffect(() => {
    const trimmed = query.trim();
    if (trimmed.length < 2) {
      setResults([]);
      setHasSearched(false);
      return;
    }
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      setSearching(true);
      setHasSearched(true);
      searchAdminOrganizations(trimmed, { includeDeleted })
        .then((next) => {
          if (!controller.signal.aborted) setResults(next.organizations);
        })
        .catch((e) => {
          if (!controller.signal.aborted) {
            setError(e instanceof Error ? e.message : String(e));
          }
        })
        .finally(() => {
          if (!controller.signal.aborted) setSearching(false);
        });
    }, 250);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [includeDeleted, query]);

  const selectOrganization = async (org: AdminOrganizationSummary) => {
    setError(null);
    setInfo(null);
    setQuery("");
    setLoadingDetail(true);
    try {
      const nextDetail = await getAdminOrganizationDetail(org.id);
      setDetail(nextDetail);
      setQuery("");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoadingDetail(false);
    }
  };

  const refreshDetail = async () => {
    if (!detail) return;
    setDetail(await getAdminOrganizationDetail(detail.organization.id));
  };

  const clearSelection = () => {
    setDetail(null);
    setInfo(null);
    setError(null);
  };

  const switchToOrganization = async (org: AdminOrganizationSummary) => {
    if (org.deleted_at) return;
    setError(null);
    setInfo(null);
    setSwitchingOrgId(org.id);
    try {
      await ctx.onSwitchOrg(org.id);
      setInfo(`Switched to ${org.name}.`);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSwitchingOrgId(null);
    }
  };


  const handleGranted = (orgName: string, amount: string) => {
    setError(null);
    setInfo(`Granted ${formatUsd(amount)} to ${orgName}.`);
    setGrantOpen(false);
    void refreshDetail();
  };

  const handleLimitUpdated = (orgName: string, limit: number) => {
    setError(null);
    setInfo(`Set ${orgName} concurrency limit to ${limit}.`);
    setLimitOpen(false);
    void refreshDetail();
  };

  const selected = detail?.organization ?? null;
  const showingResults = query.trim().length >= 2;

  return (
    <div className="px-6 py-6">
      <div className="mb-6">
        <h1 className="text-xl font-medium">Admin</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Inspect organizations, manage limits, and grant credits.
        </p>
      </div>

      {error ? (
        <Banner variant="error" onDismiss={() => setError(null)}>
          {error}
        </Banner>
      ) : null}
      {info ? (
        <Banner variant="success" onDismiss={() => setInfo(null)}>
          {info}
        </Banner>
      ) : null}

      <Card className="mb-6">
        <CardHeader>
          <div className="flex items-start gap-2.5">
            <Building2 className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" />
            <div>
              <CardTitle className="text-base">Organizations</CardTitle>
              <CardDescription className="mt-1">
                Search for an organization to inspect users, agents, and usage,
                or grant credits.
              </CardDescription>
            </div>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
            <div className="relative flex-1 sm:max-w-md">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
              <Input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search by name, slug, id, or creator email"
                className="pl-9"
              />
            </div>
            <label className="flex shrink-0 items-center gap-2 text-sm text-muted-foreground sm:px-1">
              <Checkbox
                checked={includeDeleted}
                onChange={(e) => setIncludeDeleted(e.target.checked)}
              />
              Include deleted
            </label>
          </div>

          {showingResults ? (
            <SearchResults
              searching={searching}
              hasSearched={hasSearched}
              results={results}
              currentOrgId={ctx.currentOrg.id}
              switchingOrgId={switchingOrgId}
              onSelect={selectOrganization}
              onSwitch={switchToOrganization}
            />
          ) : loadingDetail ? (
            <DetailSkeleton />
          ) : detail ? (
            <OrganizationDetail
              detail={detail}
              currentOrgId={ctx.currentOrg.id}
              switchingOrgId={switchingOrgId}
              onBack={clearSelection}
              onGrant={() => setGrantOpen(true)}
              onUpdateLimit={() => setLimitOpen(true)}
              onSwitch={switchToOrganization}
            />
          ) : (
            <EmptyState>
              Type at least 2 characters to search. Results are limited so the
              admin page never loads every organization.
            </EmptyState>
          )}
        </CardContent>
      </Card>

      {selected ? (
        <>
          <GrantSheet
            open={grantOpen}
            onOpenChange={setGrantOpen}
            target={{ id: selected.id, name: selected.name }}
            onGranted={handleGranted}
          />
          <LimitSheet
            open={limitOpen}
            onOpenChange={setLimitOpen}
            target={{
              id: selected.id,
              name: selected.name,
              concurrencyLimit: selected.outstanding_message_limit,
            }}
            onUpdated={handleLimitUpdated}
          />
        </>
      ) : null}
    </div>
  );
}

function SearchResults({
  searching,
  hasSearched,
  results,
  currentOrgId,
  switchingOrgId,
  onSelect,
  onSwitch,
}: {
  searching: boolean;
  hasSearched: boolean;
  results: AdminOrganizationSummary[];
  currentOrgId: string;
  switchingOrgId: string | null;
  onSelect: (org: AdminOrganizationSummary) => void;
  onSwitch: (org: AdminOrganizationSummary) => Promise<void>;
}) {
  if (searching) {
    return (
      <div className="space-y-2">
        <Skeleton className="h-16 w-full" />
        <Skeleton className="h-16 w-full" />
        <Skeleton className="h-16 w-full" />
      </div>
    );
  }
  if (results.length === 0) {
    return (
      <EmptyState>
        {hasSearched ? "No matching organizations." : "Searching…"}
      </EmptyState>
    );
  }
  return (
    <div className="overflow-hidden border border-border">
      <ul className="divide-y divide-border">
        {results.map((org) => {
          const isCurrent = currentOrgId === org.id;
          const isDeleted = Boolean(org.deleted_at);
          const isSwitching = switchingOrgId === org.id;
          return (
            <li
              key={org.id}
              className="flex items-center gap-4 pr-4 transition-colors hover:bg-muted/40"
            >
              <button
                type="button"
                onClick={() => onSelect(org)}
                className="flex flex-1 items-center gap-6 px-4 py-3 text-left"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <span className="truncate font-medium">{org.name}</span>
                    {isDeleted ? <DeletedBadge /> : null}
                    {isCurrent ? <ActiveBadge /> : null}
                  </div>
                  <div className="mt-0.5 truncate text-xs text-muted-foreground">
                    <span className="font-mono">{org.slug}</span>
                    <span className="px-1.5">·</span>
                    {org.created_by_email}
                  </div>
                </div>
                <div className="hidden shrink-0 items-center gap-6 sm:flex">
                  <ResultMetric label="Agents" value={formatCount(org.agent_count)} />
                  <ResultMetric
                    label="Sessions"
                    value={formatCount(org.session_count)}
                  />
                  <ResultMetric
                    label="Credits"
                    value={formatUsd(org.credit_remaining_usd)}
                  />
                </div>
              </button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => void onSwitch(org)}
                disabled={isCurrent || isDeleted || isSwitching}
                className="shrink-0"
              >
                {isCurrent
                  ? "Current"
                  : isSwitching
                    ? "Switching…"
                    : "Switch"}
              </Button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function ResultMetric({ label, value }: { label: string; value: string }) {
  return (
    <div className="w-20 text-right">
      <div className="text-sm tabular-nums text-foreground">{value}</div>
      <div className="text-[10px] uppercase tracking-widest text-muted-foreground">
        {label}
      </div>
    </div>
  );
}

function OrganizationDetail({
  detail,
  currentOrgId,
  switchingOrgId,
  onBack,
  onGrant,
  onUpdateLimit,
  onSwitch,
}: {
  detail: AdminOrganizationDetail;
  currentOrgId: string;
  switchingOrgId: string | null;
  onBack: () => void;
  onGrant: () => void;
  onUpdateLimit: () => void;
  onSwitch: (org: AdminOrganizationSummary) => Promise<void>;
}) {
  const org = detail.organization;
  const isCurrent = currentOrgId === org.id;
  const isDeleted = Boolean(org.deleted_at);
  const isSwitching = switchingOrgId === org.id;
  return (
    <div className="flex flex-col gap-6 border-t border-border pt-5">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <h2 className="truncate text-xl font-medium tracking-tight">
              {org.name}
            </h2>
            {isDeleted ? <DeletedBadge /> : null}
            {isCurrent ? <ActiveBadge /> : null}
          </div>
          <dl className="mt-2 grid gap-x-4 gap-y-1 text-xs sm:grid-cols-[max-content_1fr]">
            <DetailRow label="slug" value={<code>{org.slug}</code>} />
            <DetailRow label="id" value={<code>{org.id}</code>} />
            <DetailRow label="created by" value={org.created_by_email} />
          </dl>
        </div>
        <div className="flex shrink-0 flex-wrap gap-2">
          <Button
            type="button"
            variant="outline"
            onClick={() => void onSwitch(org)}
            disabled={isCurrent || isDeleted || isSwitching}
            className="gap-2"
          >
            <ArrowRightLeft className="h-4 w-4" />
            {isCurrent
              ? "Current"
              : isSwitching
                ? "Switching…"
                : "Switch to Org"}
          </Button>
          <Button
            type="button"
            variant="outline"
            onClick={onUpdateLimit}
            className="gap-2"
          >
            <Sliders className="h-4 w-4" />
            Update Limit
          </Button>
          <Button type="button" onClick={onGrant} className="gap-2">
            <Plus className="h-4 w-4" />
            Grant Credits
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            onClick={onBack}
            aria-label="Close organization detail"
          >
            <X className="h-4 w-4" />
          </Button>
        </div>
      </div>

      <div className="grid grid-cols-2 gap-px overflow-hidden border border-border bg-border sm:grid-cols-3 lg:grid-cols-6">
        <Stat
          label="Credits remaining"
          value={formatUsd(org.credit_remaining_usd)}
          emphasized
        />
        <Stat label="Spent" value={formatUsd(org.credit_used_usd)} />
        <Stat
          label="Concurrency"
          value={formatCount(org.outstanding_message_limit)}
        />
        <Stat label="Users" value={formatCount(detail.users.length)} />
        <Stat label="Agents" value={formatCount(org.agent_count)} />
        <Stat label="Sessions" value={formatCount(org.session_count)} />
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        <section className="border border-border p-4">
          <div className="mb-2 flex items-center gap-2">
            <Users className="h-4 w-4 text-muted-foreground" />
            <h3 className="flex-1 text-sm font-medium">Users</h3>
            <span className="text-xs tabular-nums text-muted-foreground">
              {detail.users.length}
            </span>
          </div>
          <DataTable
              empty="No users in this organization."
              headers={[
                { key: "user", label: "User" },
                { key: "sessions", label: "Sessions", align: "right" },
                { key: "spend", label: "Spend", align: "right" },
              ]}
              rows={detail.users.map((user) => ({
                key: user.user_id,
                cells: {
                  user: (
                    <div className="min-w-0">
                      <div className="truncate">
                        {user.display_name ?? user.email}
                      </div>
                      {user.display_name ? (
                        <div className="truncate text-xs text-muted-foreground">
                          {user.email}
                        </div>
                      ) : null}
                    </div>
                  ),
                  sessions: (
                    <span className="tabular-nums">
                      {formatCount(user.session_count)}
                    </span>
                  ),
                  spend: (
                    <span className="tabular-nums">
                      {formatUsd(user.total_cost_usd)}
                    </span>
                  ),
                },
              }))}
            />
        </section>

        <section className="border border-border p-4">
          <div className="mb-2 flex items-center gap-2">
            <Bot className="h-4 w-4 text-muted-foreground" />
            <h3 className="flex-1 text-sm font-medium">Agents</h3>
            <span className="text-xs tabular-nums text-muted-foreground">
              {detail.agents.length}
            </span>
          </div>
          <DataTable
              empty="No agents yet."
              headers={[
                { key: "agent", label: "Agent" },
                { key: "sessions", label: "Sessions", align: "right" },
                { key: "spend", label: "Spend", align: "right" },
              ]}
              rows={detail.agents.map((agent) => ({
                key: agent.id,
                cells: {
                  agent: (
                    <div className="min-w-0">
                      <div className="truncate">{agent.name}</div>
                      <div className="truncate font-mono text-xs text-muted-foreground">
                        {agent.id}
                      </div>
                    </div>
                  ),
                  sessions: (
                    <span className="tabular-nums">
                      {formatCount(agent.session_count)}
                    </span>
                  ),
                  spend: (
                    <span className="tabular-nums">
                      {formatUsd(agent.total_cost_usd)}
                    </span>
                  ),
                },
              }))}
            />
        </section>
      </div>
    </div>
  );
}

function Stat({
  label,
  value,
  emphasized,
}: {
  label: string;
  value: string;
  emphasized?: boolean;
}) {
  return (
    <div className="bg-card p-4">
      <div
        className={
          emphasized
            ? "text-xl font-medium tabular-nums tracking-tight"
            : "text-base font-medium tabular-nums"
        }
      >
        {value}
      </div>
      <div className="mt-1 text-[10px] uppercase tracking-widest text-muted-foreground">
        {label}
      </div>
    </div>
  );
}

function DetailRow({
  label,
  value,
}: {
  label: string;
  value: ReactNode;
}) {
  return (
    <>
      <dt className="uppercase tracking-widest text-muted-foreground">
        {label}
      </dt>
      <dd className="min-w-0 truncate text-foreground">{value}</dd>
    </>
  );
}

function DeletedBadge() {
  return (
    <span className="border border-destructive/40 px-1.5 py-0.5 text-[10px] uppercase tracking-widest text-destructive">
      Deleted
    </span>
  );
}

function ActiveBadge() {
  return (
    <span className="border border-brand/60 bg-brand/10 px-1.5 py-0.5 text-[10px] uppercase tracking-widest text-brand">
      Active
    </span>
  );
}

function EmptyState({ children }: { children: ReactNode }) {
  return (
    <div className="border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
      {children}
    </div>
  );
}

function Banner({
  variant,
  children,
  onDismiss,
}: {
  variant: "error" | "success";
  children: ReactNode;
  onDismiss: () => void;
}) {
  const tone =
    variant === "error"
      ? "border-destructive/50 bg-destructive/10"
      : "border-brand/60 bg-brand/10";
  return (
    <div
      className={`mb-4 flex items-start justify-between gap-3 border ${tone} p-3 text-sm`}
    >
      <div className="flex-1">{children}</div>
      <button
        type="button"
        onClick={onDismiss}
        className="text-xs uppercase tracking-widest text-muted-foreground hover:text-foreground"
      >
        Dismiss
      </button>
    </div>
  );
}

function DetailSkeleton() {
  return (
    <div className="space-y-6 border-t border-border pt-5">
      <div>
        <Skeleton className="h-6 w-48" />
        <Skeleton className="mt-2 h-3 w-72" />
      </div>
      <div className="grid grid-cols-2 gap-px overflow-hidden border border-border bg-border sm:grid-cols-3 lg:grid-cols-6">
        {[0, 1, 2, 3, 4, 5].map((i) => (
          <div key={i} className="bg-card p-4">
            <Skeleton className="h-5 w-20" />
            <Skeleton className="mt-2 h-3 w-16" />
          </div>
        ))}
      </div>
      <div className="grid gap-6 lg:grid-cols-2">
        {[0, 1].map((i) => (
          <div key={i} className="space-y-3 border border-border p-4">
            <Skeleton className="h-5 w-32" />
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-3/4" />
          </div>
        ))}
      </div>
    </div>
  );
}

type Header = { key: string; label: string; align?: "left" | "right" };
type Row = { key: string; cells: Record<string, ReactNode> };

function DataTable({
  headers,
  rows,
  empty,
}: {
  headers: Header[];
  rows: Row[];
  empty: string;
}) {
  if (rows.length === 0) {
    return <div className="py-2 text-sm text-muted-foreground">{empty}</div>;
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead className="border-b border-border text-xs uppercase tracking-widest text-muted-foreground">
          <tr>
            {headers.map((header) => (
              <th
                key={header.key}
                className={
                  "py-2 pr-4 font-medium" +
                  (header.align === "right" ? " text-right" : "")
                }
              >
                {header.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {rows.map((row) => (
            <tr key={row.key}>
              {headers.map((header) => (
                <td
                  key={header.key}
                  className={
                    "py-3 pr-4 align-middle" +
                    (header.align === "right" ? " text-right" : "")
                  }
                >
                  {row.cells[header.key]}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function LimitSheet({
  open,
  onOpenChange,
  target,
  onUpdated,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  target: LimitTarget;
  onUpdated: (orgName: string, limit: number) => void;
}) {
  const [limit, setLimit] = useState(String(target.concurrencyLimit));
  const [busy, setBusy] = useState(false);
  const [sheetError, setSheetError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setLimit(String(target.concurrencyLimit));
      setSheetError(null);
    }
  }, [open, target.concurrencyLimit]);

  async function handleSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const parsed = Number.parseInt(limit.trim(), 10);
    if (!Number.isFinite(parsed) || parsed < 1) {
      setSheetError("Concurrency limit must be a positive integer.");
      return;
    }
    setBusy(true);
    setSheetError(null);
    try {
      const updated = await updateAdminOrganizationLimits(target.id, {
        outstanding_message_limit: parsed,
      });
      onUpdated(target.name, updated.outstanding_message_limit);
    } catch (err) {
      setSheetError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="flex flex-col gap-6">
        <SheetHeader>
          <SheetTitle>Update Concurrency Limit</SheetTitle>
          <SheetDescription>
            Set how many queued or running messages {target.name} can have at once.
          </SheetDescription>
        </SheetHeader>

        <form
          onSubmit={handleSubmit}
          className="flex flex-1 flex-col gap-5 overflow-y-auto"
        >
          <Field label="Organization">
            <div className="text-sm">
              {target.name}
              <div className="font-mono text-xs text-muted-foreground">
                {target.id}
              </div>
            </div>
          </Field>

          <Field label="Concurrency limit" htmlFor="concurrency-limit">
            <Input
              id="concurrency-limit"
              value={limit}
              onChange={(e) => setLimit(e.target.value)}
              inputMode="numeric"
              min={1}
              type="number"
              required
              autoFocus
            />
          </Field>

          {sheetError ? (
            <div className="border border-destructive/50 bg-destructive/10 p-3 text-sm">
              {sheetError}
            </div>
          ) : null}

          <SheetFooter className="mt-auto pt-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => onOpenChange(false)}
              disabled={busy}
            >
              Cancel
            </Button>
            <Button type="submit" disabled={busy || !limit.trim()}>
              {busy ? "Saving…" : "Save Limit"}
            </Button>
          </SheetFooter>
        </form>
      </SheetContent>
    </Sheet>
  );
}

function GrantSheet({
  open,
  onOpenChange,
  target,
  onGranted,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  target: GrantTarget;
  onGranted: (orgName: string, amount: string) => void;
}) {
  const [amountUsd, setAmountUsd] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [sheetError, setSheetError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setAmountUsd("");
      setNote("");
      setSheetError(null);
    }
  }, [open]);

  async function handleSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setBusy(true);
    setSheetError(null);
    try {
      const grant = await grantAdminCredits({
        organization_id: target.id,
        amount_usd: amountUsd.trim(),
        note: note.trim() || null,
      });
      onGranted(target.name, grant.amount_usd);
    } catch (err) {
      setSheetError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="flex flex-col gap-6">
        <SheetHeader>
          <SheetTitle>Grant Credits</SheetTitle>
          <SheetDescription>
            Add managed-runtime credits to {target.name}.
          </SheetDescription>
        </SheetHeader>

        <form
          onSubmit={handleSubmit}
          className="flex flex-1 flex-col gap-5 overflow-y-auto"
        >
          <Field label="Organization">
            <div className="text-sm">
              {target.name}
              <div className="font-mono text-xs text-muted-foreground">
                {target.id}
              </div>
            </div>
          </Field>

          <Field label="Amount (USD)" htmlFor="grant-amount">
            <Input
              id="grant-amount"
              value={amountUsd}
              onChange={(e) => setAmountUsd(e.target.value)}
              placeholder="0.00"
              inputMode="decimal"
              required
              autoFocus
            />
          </Field>

          <Field label="Note" htmlFor="grant-note" optional>
            <Input
              id="grant-note"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="e.g. Q2 partnership grant"
            />
          </Field>

          {sheetError ? (
            <div className="border border-destructive/50 bg-destructive/10 p-3 text-sm">
              {sheetError}
            </div>
          ) : null}

          <SheetFooter className="mt-auto pt-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => onOpenChange(false)}
              disabled={busy}
            >
              Cancel
            </Button>
            <Button type="submit" disabled={busy || !amountUsd.trim()}>
              {busy ? "Granting…" : "Grant Credits"}
            </Button>
          </SheetFooter>
        </form>
      </SheetContent>
    </Sheet>
  );
}

function Field({
  label,
  htmlFor,
  optional,
  children,
}: {
  label: string;
  htmlFor?: string;
  optional?: boolean;
  children: ReactNode;
}) {
  return (
    <div className="flex flex-col gap-2">
      <label
        htmlFor={htmlFor}
        className="text-xs uppercase tracking-widest text-muted-foreground"
      >
        {label}
        {optional ? (
          <span className="ml-1 lowercase tracking-normal text-muted-foreground/70">
            (optional)
          </span>
        ) : null}
      </label>
      {children}
    </div>
  );
}

function formatCount(value: number): string {
  return value.toLocaleString();
}
