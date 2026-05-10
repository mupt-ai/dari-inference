import {
  FormEvent,
  useEffect,
  useState,
  type ComponentType,
  type ReactNode,
} from "react";
import { Bot, Building2, Plus, Search, Users } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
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

type GrantTarget = { id: string; name: string };
type LimitTarget = { id: string; name: string; concurrencyLimit: number };

export default function Admin() {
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
    setLoadingDetail(true);
    try {
      setDetail(await getAdminOrganizationDetail(org.id));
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

  return (
    <div className="px-6 py-6">
      <div className="mb-6 flex items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-medium">Admin</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Search for an organization, select it, then inspect users, agents,
            usage, and credit grants.
          </p>
        </div>
        <div className="flex gap-2">
          <Button
            type="button"
            variant="outline"
            onClick={() => setLimitOpen(true)}
            disabled={!selected}
          >
            Update limit
          </Button>
          <Button
            type="button"
            onClick={() => setGrantOpen(true)}
            disabled={!selected}
            className="gap-2"
          >
            <Plus className="h-4 w-4" />
            Grant credits
          </Button>
        </div>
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

      <div className="space-y-6">
        <Card>
          <CardHeader className="flex-row items-center gap-2 space-y-0">
            <Search className="h-4 w-4 text-muted-foreground" />
            <CardTitle className="text-base">Find organization</CardTitle>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="space-y-2">
              <Input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search name, slug, id, or creator email"
                autoFocus
              />
              <label className="flex items-center gap-2 text-sm text-muted-foreground">
                <input
                  type="checkbox"
                  checked={includeDeleted}
                  onChange={(e) => setIncludeDeleted(e.target.checked)}
                  className="h-4 w-4"
                />
                Include deleted organizations
              </label>
            </div>
            <div className="space-y-2">
              {searching ? (
                <SearchSkeleton />
              ) : results.length > 0 ? (
                <DataTable
                  empty="No matching organizations."
                  headers={[
                    { key: "org", label: "Organization" },
                    { key: "owner", label: "Created by" },
                    { key: "agents", label: "Agents", align: "right" },
                    { key: "sessions", label: "Sessions", align: "right" },
                  ]}
                  rows={results.map((org) => ({
                    key: org.id,
                    cells: {
                      org: (
                        <button
                          type="button"
                          onClick={() => void selectOrganization(org)}
                          className="text-left hover:text-foreground"
                        >
                          <NameWithId
                            name={org.name}
                            id={org.id}
                            deletedAt={org.deleted_at}
                          />
                        </button>
                      ),
                      owner: org.created_by_email,
                      agents: <span className="tabular-nums">{formatCount(org.agent_count)}</span>,
                      sessions: <span className="tabular-nums">{formatCount(org.session_count)}</span>,
                    },
                  }))}
                />
              ) : hasSearched ? (
                <div className="py-2 text-sm text-muted-foreground">
                  No matching organizations.
                </div>
              ) : (
                <div className="py-2 text-sm text-muted-foreground">
                  Type at least 2 characters to search. Results are limited so
                  the admin page never loads every organization.
                </div>
              )}
            </div>
          </CardContent>
        </Card>

        {loadingDetail ? (
          <LoadingSkeleton />
        ) : detail ? (
          <OrganizationDetail
            detail={detail}
            onGrant={() => setGrantOpen(true)}
            onUpdateLimit={() => setLimitOpen(true)}
          />
        ) : (
          <Card>
            <CardContent className="py-10 text-sm text-muted-foreground">
              Select an organization to view its users, agents, sessions, and
              credit balance.
            </CardContent>
          </Card>
        )}
      </div>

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

function OrganizationDetail({
  detail,
  onGrant,
  onUpdateLimit,
}: {
  detail: AdminOrganizationDetail;
  onGrant: () => void;
  onUpdateLimit: () => void;
}) {
  const org = detail.organization;
  return (
    <div className="space-y-6">
      <Section title="Organization" count={1} icon={Building2}>
        <DataTable
          empty="No organization selected."
          headers={[
            { key: "org", label: "Organization" },
            { key: "owner", label: "Created by" },
            { key: "credits", label: "Remaining credits", align: "right" },
            { key: "spent", label: "Spent", align: "right" },
            { key: "limit", label: "Concurrency", align: "right" },
            { key: "agents", label: "Agents", align: "right" },
            { key: "sessions", label: "Sessions", align: "right" },
            { key: "actions", label: "", align: "right" },
          ]}
          rows={[
            {
              key: org.id,
              cells: {
                org: (
                  <NameWithId
                    name={org.name}
                    id={org.id}
                    deletedAt={org.deleted_at}
                  />
                ),
                owner: org.created_by_email,
                credits: <CreditsCell org={org} />,
                spent: <span className="tabular-nums">{formatUsd(org.credit_used_usd)}</span>,
                limit: <span className="tabular-nums">{formatCount(org.outstanding_message_limit)}</span>,
                agents: <span className="tabular-nums">{formatCount(org.agent_count)}</span>,
                sessions: <span className="tabular-nums">{formatCount(org.session_count)}</span>,
                actions: (
                  <div className="flex justify-end gap-2">
                    <Button type="button" variant="outline" size="sm" onClick={onUpdateLimit}>
                      Limit
                    </Button>
                    <Button type="button" variant="outline" size="sm" onClick={onGrant}>
                      Grant
                    </Button>
                  </div>
                ),
              },
            },
          ]}
        />
      </Section>

      <Section title="Users" count={detail.users.length} icon={Users}>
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
                <div>
                  <div>{user.display_name ?? user.email}</div>
                  {user.display_name ? (
                    <div className="text-xs text-muted-foreground">{user.email}</div>
                  ) : null}
                </div>
              ),
              sessions: <span className="tabular-nums">{formatCount(user.session_count)}</span>,
              spend: <span className="tabular-nums">{formatUsd(user.total_cost_usd)}</span>,
            },
          }))}
        />
      </Section>

      <Section title="Agents" count={detail.agents.length} icon={Bot}>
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
              agent: <NameWithId name={agent.name} id={agent.id} />,
              sessions: <span className="tabular-nums">{formatCount(agent.session_count)}</span>,
              spend: <span className="tabular-nums">{formatUsd(agent.total_cost_usd)}</span>,
            },
          }))}
        />
      </Section>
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

function LoadingSkeleton() {
  return (
    <div className="space-y-6">
      {[0, 1, 2].map((i) => (
        <Card key={i}>
          <CardHeader>
            <Skeleton className="h-5 w-40" />
          </CardHeader>
          <CardContent className="space-y-3">
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-3/4" />
          </CardContent>
        </Card>
      ))}
    </div>
  );
}

function SearchSkeleton() {
  return (
    <div className="space-y-2">
      <Skeleton className="h-16 w-full" />
      <Skeleton className="h-16 w-full" />
      <Skeleton className="h-16 w-full" />
    </div>
  );
}

function NameWithId({
  name,
  id,
  deletedAt,
}: {
  name: string;
  id: string;
  deletedAt?: string | null;
}) {
  return (
    <div>
      <div className="flex items-center gap-2">
        <span>{name}</span>
        {deletedAt ? (
          <span className="border border-destructive/40 px-1.5 py-0.5 text-[10px] uppercase tracking-widest text-destructive">
            Deleted
          </span>
        ) : null}
      </div>
      <div className="font-mono text-xs text-muted-foreground">{id}</div>
    </div>
  );
}

function CreditsCell({ org }: { org: AdminOrganizationSummary }) {
  return (
    <span className="tabular-nums">
      {formatUsd(org.credit_remaining_usd)}
    </span>
  );
}

type Header = { key: string; label: string; align?: "left" | "right" };
type Row = { key: string; cells: Record<string, ReactNode> };

function Section({
  title,
  count,
  icon: Icon,
  children,
}: {
  title: string;
  count: number;
  icon: ComponentType<{ className?: string }>;
  children: ReactNode;
}) {
  return (
    <Card>
      <CardHeader className="flex-row items-center gap-2 space-y-0">
        <Icon className="h-4 w-4 text-muted-foreground" />
        <CardTitle className="flex-1 text-base">{title}</CardTitle>
        <span className="tabular-nums text-xs text-muted-foreground">
          {count}
        </span>
      </CardHeader>
      <CardContent>{children}</CardContent>
    </Card>
  );
}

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
          <SheetTitle>Update concurrency limit</SheetTitle>
          <SheetDescription>
            Set how many queued or running messages {target.name} can have at once.
          </SheetDescription>
        </SheetHeader>

        <form
          onSubmit={handleSubmit}
          className="flex flex-1 flex-col gap-5 overflow-y-auto"
        >
          <Field label="Organization">
            <NameWithId name={target.name} id={target.id} />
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
              {busy ? "Saving…" : "Save limit"}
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
          <SheetTitle>Grant credits</SheetTitle>
          <SheetDescription>
            Add managed-runtime credits to {target.name}.
          </SheetDescription>
        </SheetHeader>

        <form
          onSubmit={handleSubmit}
          className="flex flex-1 flex-col gap-5 overflow-y-auto"
        >
          <Field label="Organization">
            <NameWithId name={target.name} id={target.id} />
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
              {busy ? "Granting…" : "Grant credits"}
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
