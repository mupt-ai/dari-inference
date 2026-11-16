import { useEffect, useRef, useState, type FormEvent } from "react";
import { useSearchParams } from "react-router-dom";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { Loader2, MoreHorizontal, X } from "lucide-react";

import { HelpTooltip } from "@/components/EvalFormSections";
import { LinkLogo } from "@/components/LinkLogo";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import {
  DIALOG_CONTENT_CLASS,
  DIALOG_OVERLAY_CLASS,
} from "@/components/ui/dialog-classes";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import {
  LINK_BUDGET_WINDOWS,
  formatTokenCount,
  linkBudgetFields,
  linkBudgetFromFields,
  listLinkGrants,
  revokeLinkGrant,
  setLinkGrantBudget,
  setLinkGrantHistory,
  type LinkBudgetStanding,
  type LinkBudgetEntry,
  type LinkConnectedApp,
} from "@/lib/link";
import { cn, errorMessage, formatDate } from "@/lib/utils";

const COMPACT = new Intl.NumberFormat("en-US", {
  notation: "compact",
  maximumFractionDigits: 1,
});

// "Claude · me@example.com", "OpenRouter Key · 4f2a".
export function connectedAppPlanName(plan: LinkConnectedApp["plans"][number]): string {
  const detail = plan.account_email ?? plan.label;
  return detail ? `${plan.title} · ${detail}` : plan.title;
}

// One line per limited window, shortest first: "312K of 500K this week".
export function connectedAppLimits(budget: LinkBudgetStanding[]): Array<{
  minutes: number;
  name: string;
  summary: string;
  percent: number;
  atCap: boolean;
}> {
  return [...budget]
    .sort((a, b) => a.window_minutes - b.window_minutes)
    .map((entry) => {
      const window = LINK_BUDGET_WINDOWS.find(
        (item) => item.minutes === entry.window_minutes,
      );
      const span = window?.span ?? "";
      return {
        minutes: entry.window_minutes,
        name: window?.label ?? `Per ${entry.window_minutes} Minutes`,
        summary: `${formatTokenCount(entry.used_tokens)} of ${formatTokenCount(entry.max_tokens)} ${span}`.trim(),
        percent: Math.min(100, Math.round((entry.used_tokens / entry.max_tokens) * 100)),
        atCap: entry.used_tokens >= entry.max_tokens,
      };
    });
}

function totalTokens(app: LinkConnectedApp): number {
  const usage = app.usage;
  return (
    usage.input_tokens +
    usage.output_tokens +
    usage.cache_read_tokens +
    usage.cache_write_tokens
  );
}

// The apps the signed-in user let use their subscriptions through Dari Link.
// An app's "Manage On Dari" link lands here with `grant=<id>`, which scrolls
// to and marks that app's card.
export function ConnectedApps({ organizationId }: { organizationId: string }) {
  const [searchParams] = useSearchParams();
  const linkedGrant = searchParams.get("grant");
  const [apps, setApps] = useState<LinkConnectedApp[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [editing, setEditing] = useState<LinkConnectedApp | null>(null);
  const [pendingRevoke, setPendingRevoke] = useState<LinkConnectedApp | null>(
    null,
  );
  const [revoking, setRevoking] = useState(false);
  const [revokeError, setRevokeError] = useState<string | null>(null);
  const [historyError, setHistoryError] = useState<string | null>(null);

  const [refreshError, setRefreshError] = useState<string | null>(null);
  const currentOrg = useRef(organizationId);

  useEffect(() => {
    let cancelled = false;
    currentOrg.current = organizationId;
    setApps(null);
    setLoadError(null);
    setRefreshError(null);
    listLinkGrants(organizationId)
      .then((grants) => {
        if (!cancelled) setApps(grants);
      })
      .catch((error: unknown) => {
        if (!cancelled) setLoadError(errorMessage(error));
      });
    return () => {
      cancelled = true;
    };
  }, [organizationId]);

  // A saved limit shows at once; the refetch then brings current usage. A
  // failed refetch keeps the cards and says so.
  function limitSaved(app: LinkConnectedApp, budget: LinkBudgetEntry[]) {
    setApps((current) =>
      current?.map((item) =>
        item.id !== app.id
          ? item
          : {
              ...item,
              budget: budget.map((entry) => {
                const before = item.budget.find(
                  (old) => old.window_minutes === entry.window_minutes,
                );
                return {
                  ...entry,
                  used_tokens: before?.used_tokens ?? 0,
                  resets_at: null,
                };
              }),
            },
      ) ?? current,
    );
    refresh();
  }

  // Refetch the list in place; a response for an org no longer shown is dropped.
  function refresh() {
    const org = organizationId;
    setRefreshError(null);
    listLinkGrants(org)
      .then((grants) => {
        if (currentOrg.current === org) setApps(grants);
      })
      .catch((error: unknown) => {
        if (currentOrg.current === org) {
          setRefreshError(`Usage did not refresh: ${errorMessage(error)}`);
        }
      });
  }

  async function revoke() {
    if (!pendingRevoke) return;
    const target = pendingRevoke;
    setRevoking(true);
    setRevokeError(null);
    try {
      await revokeLinkGrant(organizationId, target.id);
      setApps((current) => current?.filter((app) => app.id !== target.id) ?? current);
      setPendingRevoke(null);
    } catch (error) {
      setRevokeError(errorMessage(error));
    } finally {
      setRevoking(false);
    }
  }

  function patchApp(id: string, change: Partial<LinkConnectedApp>) {
    setApps(
      (current) =>
        current?.map((app) => (app.id === id ? { ...app, ...change } : app)) ?? current,
    );
  }

  // Flips at once, and back if Dari refuses.
  async function setHistory(app: LinkConnectedApp, saveHistory: boolean) {
    setHistoryError(null);
    patchApp(app.id, { save_history: saveHistory });
    try {
      await setLinkGrantHistory(organizationId, app.id, saveHistory);
    } catch (error) {
      patchApp(app.id, { save_history: !saveHistory });
      setHistoryError(errorMessage(error));
    }
  }

  return (
    <div className="space-y-4">
      {loadError ? (
        <div className="rounded-md border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {loadError}
        </div>
      ) : apps === null ? (
        <div className="text-sm text-muted-foreground">Loading…</div>
      ) : (
        <>
          {refreshError ? (
            <div
              role="status"
              className="rounded-md border border-warning/40 bg-warning/10 p-3 text-sm text-warning"
            >
              {refreshError}{" "}
              <button
                type="button"
                onClick={refresh}
                className="rounded-sm underline underline-offset-4 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                Retry
              </button>
            </div>
          ) : null}
          {historyError ? (
            <div
              role="alert"
              className="rounded-md border border-destructive/50 bg-destructive/10 p-3 text-sm"
            >
              {historyError}
            </div>
          ) : null}
          <ConnectedAppCards
            apps={apps}
            highlighted={linkedGrant}
            onEditLimit={setEditing}
            onSaveHistoryChange={(app, value) => void setHistory(app, value)}
            onDisconnect={setPendingRevoke}
          />
        </>
      )}

      {editing ? (
        <LimitDialog
          organizationId={organizationId}
          app={editing}
          onClose={() => setEditing(null)}
          onSaved={(budget) => limitSaved(editing, budget)}
        />
      ) : null}

      <ConfirmDialog
        open={pendingRevoke !== null}
        onOpenChange={(open) => {
          if (!open && !revoking) {
            setPendingRevoke(null);
            setRevokeError(null);
          }
        }}
        title={`Disconnect ${pendingRevoke?.app_name ?? "App"}?`}
        description="The app loses access to your subscriptions at once. Connect it again from the app."
        confirmLabel="Disconnect"
        cancelLabel="Cancel"
        variant="destructive"
        confirming={revoking}
        onConfirm={() => void revoke()}
        error={revokeError}
      />
    </div>
  );
}

type CardHandlers = {
  onEditLimit: (app: LinkConnectedApp) => void;
  onSaveHistoryChange: (app: LinkConnectedApp, saveHistory: boolean) => void;
  onDisconnect: (app: LinkConnectedApp) => void;
};

export function ConnectedAppCards({
  apps,
  highlighted = null,
  ...handlers
}: CardHandlers & {
  apps: LinkConnectedApp[];
  // The grant a "Manage On Dari" link named.
  highlighted?: string | null;
}) {
  if (apps.length === 0) {
    return (
      <div className="border border-border bg-card p-4">
        <h3 className="text-sm font-medium">No Apps Connected</h3>
        <p className="mt-1 text-sm text-muted-foreground">
          When an app asks to use your AI plans, it shows up here.
        </p>
      </div>
    );
  }
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      {apps.map((app) => (
        <ConnectedAppCard
          key={app.id}
          app={app}
          highlighted={app.id === highlighted}
          {...handlers}
        />
      ))}
    </div>
  );
}

function ConnectedAppCard({
  app,
  highlighted,
  onEditLimit,
  onSaveHistoryChange,
  onDisconnect,
}: CardHandlers & { app: LinkConnectedApp; highlighted: boolean }) {
  const ref = useRef<HTMLElement>(null);
  useEffect(() => {
    if (highlighted) ref.current?.scrollIntoView({ block: "center" });
  }, [highlighted]);
  const limits = connectedAppLimits(app.budget);
  const historyId = `connected-app-history-${app.id}`;

  return (
    <article
      ref={ref}
      id={`grant-${app.id}`}
      aria-current={highlighted ? "true" : undefined}
      aria-label={app.app_name}
      className={cn(
        "border bg-card",
        highlighted ? "border-brand/60" : "border-border",
      )}
    >
      <div className="flex items-center justify-between gap-4 px-4 py-3">
        <div className="flex min-w-0 items-center gap-3">
          <span
            aria-hidden="true"
            className="inline-flex size-9 shrink-0 items-center justify-center rounded-md bg-foreground/[0.07] text-sm font-medium"
          >
            {app.app_name.trim().charAt(0).toUpperCase()}
          </span>
          <div className="min-w-0">
            <h2 className="truncate text-[15px] font-medium tracking-[-0.01em]">
              {app.app_name}
            </h2>
            <p className="text-xs text-faint">
              Connected {formatDate(app.created_at)}
            </p>
          </div>
        </div>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button
              type="button"
              aria-label={`Actions for ${app.app_name}`}
              className="-mr-2 inline-flex size-8 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
            >
              <MoreHorizontal className="size-4" aria-hidden="true" />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem onSelect={() => onEditLimit(app)}>
              Edit Usage Limit
            </DropdownMenuItem>
            <DropdownMenuItem
              className="text-destructive focus:text-destructive"
              onSelect={() => onDisconnect(app)}
            >
              Disconnect
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>

      <div className="border-t border-border px-4 text-[13px]">
        <div className="flex min-h-11 items-center justify-between gap-4 border-b border-border py-1.5">
          <span className="text-faint">Shared</span>
          <div className="flex flex-wrap justify-end gap-1.5">
            {app.plans.length === 0 ? (
              <span className="text-muted-foreground">Nothing</span>
            ) : (
              app.plans.map((plan) => (
                <span
                  key={plan.id}
                  className="inline-flex h-6 items-center gap-1.5 rounded-sm bg-foreground/[0.07] px-1.5 text-xs text-muted-foreground"
                >
                  <LinkLogo
                    id={plan.kind === "api_key" ? plan.provider : plan.kind}
                    name={plan.title}
                    className="size-3.5 text-[9px]"
                  />
                  {connectedAppPlanName(plan)}
                </span>
              ))
            )}
          </div>
        </div>
        <div className="flex min-h-11 items-center justify-between gap-4 border-b border-border py-1.5">
          <span className="text-faint">Usage</span>
          <span className="tabular-nums text-muted-foreground">
            {COMPACT.format(app.usage.requests)}{" "}
            {app.usage.requests === 1 ? "request" : "requests"} ·{" "}
            {COMPACT.format(totalTokens(app))} tokens
          </span>
        </div>
        <div className="flex min-h-11 items-center justify-between gap-4 border-b border-border py-1.5">
          <span className="text-faint">Usage Limit</span>
          {limits.length === 0 ? (
            <span className="inline-flex items-center gap-3">
              <span className="text-muted-foreground">No usage limit</span>
              <button
                type="button"
                onClick={() => onEditLimit(app)}
                className="rounded-sm font-medium text-foreground underline decoration-foreground/35 underline-offset-4 hover:decoration-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                Add Limit
              </button>
            </span>
          ) : (
            <button
              type="button"
              onClick={() => onEditLimit(app)}
              aria-label={`Edit usage limit for ${app.app_name}`}
              className="-mr-1.5 flex w-60 flex-col gap-1.5 rounded-md px-1.5 py-1 hover:bg-accent focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
            >
              {limits.map((limit) => (
                <span key={limit.minutes} className="block w-full">
                  <span className="flex justify-between gap-2 text-xs">
                    <span className="text-muted-foreground">{limit.name}</span>
                    <span
                      className={cn(
                        "tabular-nums",
                        limit.atCap ? "text-warning" : "text-foreground",
                      )}
                    >
                      {limit.summary}
                    </span>
                  </span>
                  <span className="mt-1 block h-1 w-full overflow-hidden rounded-full bg-muted">
                    <span
                      className={cn(
                        "block h-full rounded-full",
                        limit.atCap ? "bg-warning" : "bg-foreground/50",
                      )}
                      style={{ width: `${limit.percent}%` }}
                    />
                  </span>
                </span>
              ))}
            </button>
          )}
        </div>
        <div className="flex min-h-11 items-center justify-between gap-4 py-1.5">
          <span className="inline-flex items-center gap-1.5">
            <label htmlFor={historyId} className="text-faint">
              Save Conversation History
            </label>
            <HelpTooltip label="About Save Conversation History" compact>
              Off: Dari keeps only routing data for the app's requests, never
              prompts or responses. On: they appear in your Activity.
            </HelpTooltip>
          </span>
          <Checkbox
            id={historyId}
            checked={app.save_history}
            onChange={(event) => onSaveHistoryChange(app, event.target.checked)}
            aria-label={`Save conversation history for ${app.app_name}`}
          />
        </div>
      </div>
    </article>
  );
}

function LimitDialog({
  organizationId,
  app,
  onClose,
  onSaved,
}: {
  organizationId: string;
  app: LinkConnectedApp;
  onClose: () => void;
  onSaved: (budget: LinkBudgetEntry[]) => void;
}) {
  const [fields, setFields] = useState(linkBudgetFields(app.budget));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const budget = linkBudgetFromFields(fields);
    if (budget === null) {
      setError("Each limit is a token count such as 500K or 2M, or blank.");
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await setLinkGrantBudget(organizationId, app.id, budget);
      onSaved(budget);
      onClose();
    } catch (saveError) {
      setError(errorMessage(saveError));
    } finally {
      setSaving(false);
    }
  }

  return (
    <DialogPrimitive.Root
      open
      onOpenChange={(open) => {
        if (!open && !saving) onClose();
      }}
    >
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className={DIALOG_OVERLAY_CLASS} />
        <DialogPrimitive.Content
          aria-describedby={undefined}
          className={cn(DIALOG_CONTENT_CLASS, "max-w-md overflow-hidden p-0")}
          // Focus the dialog, not its help tooltip, so the tooltip stays shut.
          onOpenAutoFocus={(event) => {
            event.preventDefault();
            (event.currentTarget as HTMLElement).focus();
          }}
        >
          <form onSubmit={save}>
            <div className="flex items-center justify-between gap-4 px-5 pb-1 pt-4">
              <div className="inline-flex items-center gap-1.5">
                <DialogPrimitive.Title className="text-[15px] font-medium tracking-[-0.01em]">
                  Usage Limit
                </DialogPrimitive.Title>
                <HelpTooltip label="About Usage Limit">
                  The most tokens {app.app_name} may use across everything you
                  share with it, counted over a rolling window. Leave a window
                  blank for no limit.
                </HelpTooltip>
              </div>
              <DialogPrimitive.Close asChild>
                <button
                  type="button"
                  aria-label="Close"
                  disabled={saving}
                  className="-my-1 -mr-2 inline-flex size-8 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                >
                  <X className="size-4" aria-hidden="true" />
                </button>
              </DialogPrimitive.Close>
            </div>
            <div className="px-5 pb-2">
              {LINK_BUDGET_WINDOWS.map((window) => {
                const used = app.budget.find(
                  (entry) => entry.window_minutes === window.minutes,
                )?.used_tokens;
                const id = `connected-app-budget-${window.minutes}`;
                return (
                  <div
                    key={window.minutes}
                    className="flex min-h-14 items-center justify-between gap-4 border-b border-border py-2 last:border-b-0"
                  >
                    <label htmlFor={id} className="min-w-0">
                      <span className="block text-sm">{window.label}</span>
                      {used !== undefined ? (
                        <span className="block text-xs text-faint tabular-nums">
                          {formatTokenCount(used)} used now
                        </span>
                      ) : null}
                    </label>
                    <span className="relative w-40 shrink-0">
                      <Input
                        id={id}
                        value={fields[window.minutes] ?? ""}
                        disabled={saving}
                        inputMode="numeric"
                        onChange={(event) =>
                          setFields((current) => ({
                            ...current,
                            [window.minutes]: event.target.value,
                          }))
                        }
                        placeholder="No limit"
                        className="pr-14 text-right tabular-nums"
                      />
                      <span className="pointer-events-none absolute inset-y-0 right-3 flex items-center text-xs text-faint">
                        tokens
                      </span>
                    </span>
                  </div>
                );
              })}
              {error ? (
                <div
                  role="alert"
                  className="mt-3 rounded-md border border-destructive/50 bg-destructive/10 p-3 text-xs"
                >
                  {error}
                </div>
              ) : null}
            </div>
            <div className="flex items-center justify-end gap-2 px-5 pb-4 pt-2">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                disabled={saving}
                onClick={onClose}
              >
                Cancel
              </Button>
              <Button type="submit" size="sm" disabled={saving}>
                {saving ? (
                  <Loader2 className="mr-2 size-3.5 animate-spin" />
                ) : null}
                Save
              </Button>
            </div>
          </form>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}
