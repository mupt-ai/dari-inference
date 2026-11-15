import { useEffect, useRef, useState, type FormEvent } from "react";
import { useSearchParams } from "react-router-dom";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { Loader2 } from "lucide-react";

import { HelpTooltip } from "@/components/EvalFormSections";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import {
  DIALOG_CONTENT_CLASS,
  DIALOG_OVERLAY_CLASS,
} from "@/components/ui/dialog-classes";
import { Input } from "@/components/ui/input";
import {
  LINK_BUDGET_WINDOWS,
  linkBudgetFromPercents,
  linkBudgetPercents,
  listLinkGrants,
  revokeLinkGrant,
  setLinkGrantBudget,
  setLinkGrantHistory,
  type LinkBudgetEntry,
  type LinkConnectedApp,
} from "@/lib/link";
import { cn, errorMessage, formatDate } from "@/lib/utils";

const COMPACT = new Intl.NumberFormat("en-US", {
  notation: "compact",
  maximumFractionDigits: 1,
});

export function connectedAppPlans(app: LinkConnectedApp): string {
  if (app.plans.length === 0) return "None";
  return app.plans
    .map(
      (plan) =>
        plan.label ?? plan.account_email ?? plan.title,
    )
    .join(", ");
}

export function connectedAppLimit(budget: LinkBudgetEntry[]): string {
  if (budget.length === 0) return "No Limit";
  return [...budget]
    .sort((a, b) => a.window_minutes - b.window_minutes)
    .map((entry) => {
      const window = LINK_BUDGET_WINDOWS.find(
        (item) => item.minutes === entry.window_minutes,
      );
      const name = window ? window.label.replace(" Window", "") : `${entry.window_minutes}m`;
      return `${Math.round(entry.max_share * 100)}% ${name}`;
    })
    .join(" · ");
}

// The apps the signed-in user let use their subscriptions through Dari Link.
// An app's "Manage On Dari" link lands here: `?section=connected-apps`
// scrolls to this section and `grant=<id>` marks that app's row.
export function ConnectedApps({ organizationId }: { organizationId: string }) {
  const [searchParams] = useSearchParams();
  const linkedGrant = searchParams.get("grant");
  const deepLinked = linkedGrant !== null || searchParams.get("section") === "connected-apps";
  const sectionRef = useRef<HTMLDivElement>(null);
  const [apps, setApps] = useState<LinkConnectedApp[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [editing, setEditing] = useState<LinkConnectedApp | null>(null);
  const [pendingRevoke, setPendingRevoke] = useState<LinkConnectedApp | null>(
    null,
  );
  const [revoking, setRevoking] = useState(false);
  const [revokeError, setRevokeError] = useState<string | null>(null);
  const [historyError, setHistoryError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setApps(null);
    setLoadError(null);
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

  useEffect(() => {
    if (deepLinked && apps !== null) sectionRef.current?.scrollIntoView({ block: "start" });
  }, [deepLinked, apps]);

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
    <div id="connected-apps" ref={sectionRef} className="scroll-mt-6 space-y-4">
      <h2 className="inline-flex items-center gap-1.5 text-base font-medium">
        Connected Apps
        <HelpTooltip label="About Connected Apps">
          Apps you let use your subscriptions and keys with Connect with Dari.
          An app uses only what you shared, never your credits.
        </HelpTooltip>
      </h2>

      {loadError ? (
        <div className="rounded-md border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {loadError}
        </div>
      ) : apps === null ? (
        <div className="text-sm text-muted-foreground">Loading…</div>
      ) : (
        <>
          {historyError ? (
            <div
              role="alert"
              className="rounded-md border border-destructive/50 bg-destructive/10 p-3 text-sm"
            >
              {historyError}
            </div>
          ) : null}
          <ConnectedAppsTable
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
          onSaved={(budget) => patchApp(editing.id, { budget })}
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

export function ConnectedAppsTable({
  apps,
  highlighted = null,
  onEditLimit,
  onSaveHistoryChange,
  onDisconnect,
}: {
  apps: LinkConnectedApp[];
  // The grant a "Manage On Dari" link named.
  highlighted?: string | null;
  onEditLimit: (app: LinkConnectedApp) => void;
  onSaveHistoryChange: (app: LinkConnectedApp, saveHistory: boolean) => void;
  onDisconnect: (app: LinkConnectedApp) => void;
}) {
  if (apps.length === 0) {
    return (
      <div className="border border-border bg-card p-4">
        <h3 className="text-sm font-medium">No Connected Apps</h3>
        <p className="mt-1 text-sm text-muted-foreground">
          Apps you connect with Connect with Dari appear here.
        </p>
      </div>
    );
  }
  return (
    <div className="overflow-x-auto border border-border bg-card">
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-border text-left text-xs font-medium text-faint">
            <th scope="col" className="px-3 py-2 font-medium">App</th>
            <th scope="col" className="px-3 py-2 font-medium">Subscriptions</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">Requests</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">Tokens</th>
            <th scope="col" className="px-3 py-2 font-medium">Usage Limit</th>
            <th scope="col" className="px-3 py-2 font-medium">
              <span className="inline-flex items-center gap-1.5">
                Save History
                <HelpTooltip label="About Save History" compact>
                  Off: Dari keeps only routing data for the app's requests,
                  never prompts or responses. On: they appear in your Activity.
                </HelpTooltip>
              </span>
            </th>
            <th scope="col" className="px-3 py-2 font-medium">Connected</th>
            <th scope="col" className="px-3 py-2">
              <span className="sr-only">Actions</span>
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {apps.map((app) => (
            <tr
              key={app.id}
              aria-current={app.id === highlighted ? "true" : undefined}
              className={cn(app.id === highlighted && "bg-accent")}
            >
              <td className="px-3 py-2 font-medium">{app.app_name}</td>
              <td className="px-3 py-2 text-muted-foreground">
                {connectedAppPlans(app)}
              </td>
              <td className="px-3 py-2 text-right tabular-nums">
                {COMPACT.format(app.usage.requests)}
              </td>
              <td className="px-3 py-2 text-right tabular-nums">
                {COMPACT.format(
                  app.usage.input_tokens +
                    app.usage.output_tokens +
                    app.usage.cache_read_tokens +
                    app.usage.cache_write_tokens,
                )}
              </td>
              <td className="px-3 py-2 text-muted-foreground">
                {connectedAppLimit(app.budget)}
              </td>
              <td className="px-3 py-2">
                <Checkbox
                  checked={app.save_history}
                  onChange={(event) => onSaveHistoryChange(app, event.target.checked)}
                  aria-label={`Save conversation history for ${app.app_name}`}
                />
              </td>
              <td className="px-3 py-2 text-muted-foreground">
                {formatDate(app.created_at)}
              </td>
              <td className="px-3 py-2">
                <div className="flex justify-end gap-1">
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => onEditLimit(app)}
                  >
                    Edit Limit
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => onDisconnect(app)}
                  >
                    Disconnect
                  </Button>
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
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
  const [percents, setPercents] = useState(linkBudgetPercents(app.budget));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const budget = linkBudgetFromPercents(percents);
    if (budget === null) {
      setError("Each limit is a whole percent from 1 to 100, or blank.");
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
          className={cn(DIALOG_CONTENT_CLASS, "max-w-sm overflow-hidden p-0")}
        >
          <form onSubmit={save}>
            <div className="border-b border-border px-4 py-3">
              <div className="inline-flex items-center gap-1.5">
                <DialogPrimitive.Title className="text-sm font-medium">
                  Usage Limit For {app.app_name}
                </DialogPrimitive.Title>
                <HelpTooltip label="About Usage Limit">
                  The most of each plan's quota window this app may use. Leave
                  a window blank for no limit.
                </HelpTooltip>
              </div>
            </div>
            <div className="space-y-3 px-4 py-4">
              <div className="grid grid-cols-2 gap-3">
                {LINK_BUDGET_WINDOWS.map((window) => (
                  <label
                    key={window.minutes}
                    htmlFor={`connected-app-budget-${window.minutes}`}
                    className="block space-y-1.5"
                  >
                    <span className="text-xs text-faint">{window.label}</span>
                    <span className="flex items-center gap-1.5">
                      <Input
                        id={`connected-app-budget-${window.minutes}`}
                        inputMode="numeric"
                        value={percents[window.minutes] ?? ""}
                        disabled={saving}
                        onChange={(event) =>
                          setPercents((current) => ({
                            ...current,
                            [window.minutes]: event.target.value,
                          }))
                        }
                        placeholder="100"
                        className="tabular-nums"
                      />
                      <span className="text-sm text-faint">%</span>
                    </span>
                  </label>
                ))}
              </div>
              {error ? (
                <div
                  role="alert"
                  className="rounded-md border border-destructive/50 bg-destructive/10 p-3 text-xs"
                >
                  {error}
                </div>
              ) : null}
            </div>
            <div className="flex justify-end gap-2 border-t border-border px-4 py-3">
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
