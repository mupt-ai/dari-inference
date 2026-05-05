import {
  FormEvent,
  useEffect,
  useState,
  type ComponentType,
  type ReactNode,
} from "react";
import { Bot, Building2, Plus, Users } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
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
  getAdminOverview,
  grantAdminCredits,
  type AdminOrganizationSummary,
  type AdminOverview,
} from "@/lib/admin";

type GrantTarget = { id: string; name: string };

export default function Admin() {
  const [overview, setOverview] = useState<AdminOverview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [grantTarget, setGrantTarget] = useState<GrantTarget | null>(null);
  const [grantOpen, setGrantOpen] = useState(false);

  const refresh = async () => {
    const next = await getAdminOverview();
    setOverview(next);
  };

  useEffect(() => {
    let cancelled = false;
    getAdminOverview()
      .then((next) => {
        if (!cancelled) setOverview(next);
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const openGrant = (target: GrantTarget | null) => {
    setGrantTarget(target);
    setGrantOpen(true);
  };

  const handleGranted = (orgName: string, amount: string) => {
    setError(null);
    setInfo(`Granted ${formatUsd(amount)} to ${orgName}.`);
    setGrantOpen(false);
    void refresh();
  };

  return (
    <div className="px-6 py-6">
      <div className="mb-6 flex items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-medium">Admin</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Platform users, agents, usage, and credit grants.
          </p>
        </div>
        <Button
          type="button"
          onClick={() => openGrant(null)}
          disabled={!overview || overview.organizations.length === 0}
          className="gap-2"
        >
          <Plus className="h-4 w-4" />
          Grant credits
        </Button>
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

      {!overview ? (
        <LoadingSkeleton />
      ) : (
        <div className="space-y-6">
          <Section
            title="Organizations"
            count={overview.organizations.length}
            icon={Building2}
          >
            <DataTable
              empty="No organizations yet."
              headers={[
                { key: "org", label: "Organization" },
                { key: "owner", label: "Created by" },
                { key: "credits", label: "Credits", align: "right" },
                { key: "spent", label: "Spent", align: "right" },
                { key: "agents", label: "Agents", align: "right" },
                { key: "sessions", label: "Sessions", align: "right" },
                { key: "actions", label: "", align: "right" },
              ]}
              rows={overview.organizations.map((org) => ({
                key: org.id,
                cells: {
                  org: <NameWithId name={org.name} id={org.id} />,
                  owner: org.created_by_email,
                  credits: <CreditsCell org={org} />,
                  spent: (
                    <span className="tabular-nums">
                      {formatUsd(org.credit_used_usd)}
                    </span>
                  ),
                  agents: (
                    <span className="tabular-nums">
                      {formatCount(org.agent_count)}
                    </span>
                  ),
                  sessions: (
                    <span className="tabular-nums">
                      {formatCount(org.session_count)}
                    </span>
                  ),
                  actions: (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() =>
                        openGrant({ id: org.id, name: org.name })
                      }
                    >
                      Grant
                    </Button>
                  ),
                },
              }))}
            />
          </Section>

          <Section
            title="Users"
            count={overview.users.length}
            icon={Users}
          >
            <DataTable
              empty="No users yet."
              headers={[
                { key: "user", label: "User" },
                { key: "orgs", label: "Orgs", align: "right" },
                { key: "agents", label: "Agents", align: "right" },
                { key: "sessions", label: "Sessions", align: "right" },
                { key: "spend", label: "Spend", align: "right" },
              ]}
              rows={overview.users.map((user) => ({
                key: user.user_id,
                cells: {
                  user: (
                    <div>
                      <div>{user.display_name ?? user.email}</div>
                      {user.display_name ? (
                        <div className="text-xs text-muted-foreground">
                          {user.email}
                        </div>
                      ) : null}
                    </div>
                  ),
                  orgs: (
                    <span className="tabular-nums">
                      {formatCount(user.organization_count)}
                    </span>
                  ),
                  agents: (
                    <span className="tabular-nums">
                      {formatCount(user.agent_count)}
                    </span>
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
          </Section>

          <Section title="Agents" count={overview.agents.length} icon={Bot}>
            <DataTable
              empty="No agents yet."
              headers={[
                { key: "agent", label: "Agent" },
                { key: "org", label: "Organization" },
                { key: "sessions", label: "Sessions", align: "right" },
                { key: "spend", label: "Spend", align: "right" },
              ]}
              rows={overview.agents.map((agent) => ({
                key: agent.id,
                cells: {
                  agent: <NameWithId name={agent.name} id={agent.id} />,
                  org: agent.organization_name,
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
          </Section>
        </div>
      )}

      {overview ? (
        <GrantSheet
          open={grantOpen}
          onOpenChange={setGrantOpen}
          target={grantTarget}
          organizations={overview.organizations}
          onSelectTarget={setGrantTarget}
          onGranted={handleGranted}
        />
      ) : null}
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

function NameWithId({ name, id }: { name: string; id: string }) {
  return (
    <div>
      <div>{name}</div>
      <div className="font-mono text-xs text-muted-foreground">{id}</div>
    </div>
  );
}

function CreditsCell({ org }: { org: AdminOrganizationSummary }) {
  const granted = Number(org.credit_granted_usd);
  const used = Number(org.credit_used_usd);
  const remaining = Number(org.credit_remaining_usd);
  const usedPct =
    granted > 0 ? Math.min(100, Math.max(0, (used / granted) * 100)) : 0;
  const exhausted = granted > 0 && remaining <= 0;
  return (
    <div className="ml-auto flex w-32 flex-col items-end gap-1">
      <div className="tabular-nums">{formatUsd(remaining)}</div>
      <div className="h-1 w-full overflow-hidden rounded-full bg-muted">
        <div
          className={exhausted ? "h-full bg-destructive" : "h-full bg-brand"}
          style={{ width: `${usedPct}%` }}
        />
      </div>
      <div className="text-[11px] text-muted-foreground">
        of {formatUsd(granted)}
      </div>
    </div>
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
    return (
      <div className="py-2 text-sm text-muted-foreground">{empty}</div>
    );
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

function GrantSheet({
  open,
  onOpenChange,
  target,
  organizations,
  onSelectTarget,
  onGranted,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  target: GrantTarget | null;
  organizations: AdminOrganizationSummary[];
  onSelectTarget: (target: GrantTarget | null) => void;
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
    if (!target) {
      setSheetError("Select an organization.");
      return;
    }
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
            Add managed-runtime credits to an organization.
          </SheetDescription>
        </SheetHeader>

        <form
          onSubmit={handleSubmit}
          className="flex flex-1 flex-col gap-5 overflow-y-auto"
        >
          <Field label="Organization">
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  type="button"
                  variant="outline"
                  className="w-full justify-between font-normal"
                  disabled={organizations.length === 0}
                >
                  <span className="truncate text-left">
                    {target ? target.name : "Select organization"}
                  </span>
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent
                align="start"
                className="max-h-72 w-72 overflow-y-auto"
              >
                <DropdownMenuLabel className="text-xs uppercase tracking-widest text-muted-foreground">
                  Organizations
                </DropdownMenuLabel>
                <DropdownMenuSeparator />
                {organizations.map((org) => (
                  <DropdownMenuItem
                    key={org.id}
                    onSelect={() =>
                      onSelectTarget({ id: org.id, name: org.name })
                    }
                    className="flex flex-col items-start gap-0.5"
                  >
                    <span>{org.name}</span>
                    <span className="font-mono text-[11px] text-muted-foreground">
                      {org.id}
                    </span>
                  </DropdownMenuItem>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>
            {target ? (
              <div className="font-mono text-[11px] text-muted-foreground">
                {target.id}
              </div>
            ) : null}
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
            <Button
              type="submit"
              disabled={busy || !target || !amountUsd.trim()}
            >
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

function formatUsd(value: string | number): string {
  const parsed = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(parsed)) return `$${value}`;
  if (parsed > 0 && parsed < 0.01) return "<$0.01";
  return parsed.toLocaleString(undefined, {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}
