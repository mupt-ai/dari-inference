import { useEffect, useState, type FormEvent } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import {
  Check,
  Copy,
  KeyRound,
  Loader2,
  MoreHorizontal,
  Pencil,
  Plus,
  Trash2,
  X,
} from "lucide-react";

import { HelpTooltip } from "@/components/EvalFormSections";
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
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { ROUTING_URL } from "@/lib/env";
import {
  createPersonalEndpoint,
  deletePersonalEndpoint,
  issuePersonalEndpointKey,
  listLinkPlans,
  listPersonalEndpoints,
  updatePersonalEndpoint,
  type EndpointSpend,
  type PersonalEndpoint,
} from "@/lib/personalEndpoint";
import { planDetail, planName, type LinkPlan } from "@/lib/linkPlans";
import { cn, copyTextToClipboard, errorMessage } from "@/lib/utils";

const PERSONAL_USE_TERMS =
  "Only for me, in apps that take my key. Not for serving others.";

const count = (value: number) =>
  new Intl.NumberFormat("en-US", { notation: "compact" }).format(value);

// Under a cent still shows it was spent.
const usd = (value: number) =>
  value > 0 && value < 0.005
    ? "<$0.01"
    : `$${value.toLocaleString(undefined, {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      })}`;

export function PersonalEndpoints({ disabled = false }: { disabled?: boolean }) {
  const [endpoints, setEndpoints] = useState<PersonalEndpoint[] | null>(null);
  const [plans, setPlans] = useState<LinkPlan[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<PersonalEndpoint | "new" | null>(null);
  const [deleting, setDeleting] = useState<PersonalEndpoint | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // The key just issued, shown once on its endpoint.
  const [issued, setIssued] = useState<{
    endpointId: string;
    key: string;
  } | null>(null);

  useEffect(() => {
    let cancelled = false;
    Promise.all([listPersonalEndpoints(), listLinkPlans()])
      .then(([items, available]) => {
        if (cancelled) return;
        setEndpoints(items);
        setPlans(available);
      })
      .catch((e) => {
        if (!cancelled) setError(errorMessage(e));
      });
    return () => {
      cancelled = true;
    };
  }, []);

  function saved(endpoint: PersonalEndpoint) {
    setEndpoints((current) => {
      const list = current ?? [];
      return list.some((item) => item.id === endpoint.id)
        ? list.map((item) => (item.id === endpoint.id ? endpoint : item))
        : [...list, endpoint];
    });
  }

  async function newKey(endpoint: PersonalEndpoint) {
    setBusy(true);
    setError(null);
    try {
      setIssued({
        endpointId: endpoint.id,
        key: await issuePersonalEndpointKey(endpoint.id),
      });
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    if (!deleting) return;
    setBusy(true);
    setDeleteError(null);
    try {
      await deletePersonalEndpoint(deleting.id);
      setEndpoints((current) =>
        (current ?? []).filter((item) => item.id !== deleting.id),
      );
      setDeleting(null);
    } catch (e) {
      setDeleteError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  const plansById = new Map(plans.map((plan) => [plan.id, plan] as const));

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-4">
        <h2 className="inline-flex items-center gap-1.5 text-base font-medium">
          Endpoints
          <HelpTooltip label="About endpoints">
            Use your subscriptions and API keys in apps that take your own key.
            Each endpoint serves you alone, on the plans and keys you choose,
            each up to its limit: a subscription up to a share of its quota,
            counting all its use, and an API key up to a monthly spend.
          </HelpTooltip>
        </h2>
        <Button
          type="button"
          size="sm"
          disabled={disabled || endpoints === null}
          onClick={() => setEditing("new")}
        >
          <Plus className="mr-1 size-3.5" aria-hidden="true" />
          Create Endpoint
        </Button>
      </div>

      {error ? (
        <div
          role="alert"
          className="rounded-md border border-destructive/50 bg-destructive/10 p-3 text-sm"
        >
          {error}
        </div>
      ) : null}

      {endpoints === null && !error ? (
        <div className="text-sm text-muted-foreground">Loading…</div>
      ) : endpoints?.length === 0 ? (
        <div className="border border-border bg-card p-4">
          <h3 className="text-sm font-medium">No Endpoints Yet</h3>
          <p className="mt-1 text-sm text-muted-foreground">
            Create one to call your subscriptions and API keys from another app.
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          {(endpoints ?? []).map((endpoint) => (
            <EndpointCard
              key={endpoint.id}
              endpoint={endpoint}
              plansById={plansById}
              issuedKey={issued?.endpointId === endpoint.id ? issued.key : null}
              disabled={disabled || busy}
              onEdit={() => setEditing(endpoint)}
              onNewKey={() => newKey(endpoint)}
              onDelete={() => {
                setDeleteError(null);
                setDeleting(endpoint);
              }}
            />
          ))}
        </div>
      )}

      {editing ? (
        <EndpointDialog
          endpoint={editing === "new" ? null : editing}
          plans={plans}
          onClose={() => setEditing(null)}
          onSaved={(endpoint, key) => {
            saved(endpoint);
            if (key) setIssued({ endpointId: endpoint.id, key });
            setEditing(null);
          }}
        />
      ) : null}

      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(open) => {
          if (!open && !busy) setDeleting(null);
        }}
        title={`Delete ${deleting?.app_name ?? "Endpoint"}?`}
        description="Apps using its keys stop working."
        confirmLabel="Delete"
        cancelLabel="Cancel"
        variant="destructive"
        confirming={busy}
        onConfirm={remove}
        error={deleteError}
      />
    </div>
  );
}

function EndpointCard({
  endpoint,
  plansById,
  issuedKey,
  disabled,
  onEdit,
  onNewKey,
  onDelete,
}: {
  endpoint: PersonalEndpoint;
  plansById: ReadonlyMap<string, LinkPlan>;
  issuedKey: string | null;
  disabled: boolean;
  onEdit: () => void;
  onNewKey: () => void;
  onDelete: () => void;
}) {
  const shared = endpoint.credential_ids.length;
  return (
    <section
      aria-label={endpoint.app_name}
      className="border border-border bg-card"
    >
      <div className="flex items-center justify-between gap-4 px-4 py-3">
        <div className="min-w-0">
          <h3 className="truncate text-sm font-medium">{endpoint.app_name}</h3>
          <p className="mt-0.5 text-xs text-muted-foreground">
            {shared} {shared === 1 ? "Plan Or Key" : "Plans And Keys"}
          </p>
        </div>
        <DropdownMenu modal={false}>
          <DropdownMenuTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              size="icon"
              disabled={disabled}
              className="size-7"
              aria-label={`Manage ${endpoint.app_name}`}
            >
              <MoreHorizontal className="size-3.5" aria-hidden="true" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="min-w-40 text-xs">
            <DropdownMenuItem onSelect={onEdit}>
              <Pencil className="size-3.5" aria-hidden="true" />
              Edit
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={onNewKey}>
              <KeyRound className="size-3.5" aria-hidden="true" />
              New Key
            </DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem
              onSelect={onDelete}
              className="text-destructive focus:text-destructive"
            >
              <Trash2 className="size-3.5" aria-hidden="true" />
              Delete
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>

      <ul className="divide-y divide-border border-t border-border">
        {endpoint.spend.map((spend) => (
          <CredentialSpend
            key={spend.credential_id}
            spend={spend}
            plan={plansById.get(spend.credential_id)}
          />
        ))}
      </ul>

      <dl className="border-t border-border px-4 text-xs">
        <CopyRow label="OpenAI Base URL" value={`${ROUTING_URL}/v1`} />
        <CopyRow label="Anthropic Base URL" value={ROUTING_URL} />
        {issuedKey ? (
          <CopyRow label="API Key" value={issuedKey} note="Shown Once" />
        ) : null}
      </dl>
    </section>
  );
}

function CredentialSpend({
  spend,
  plan,
}: {
  spend: EndpointSpend;
  plan: LinkPlan | undefined;
}) {
  // A plan still limited in dollars, as before shares, shows its dollars.
  const key = plan?.kind === "api_key" || spend.monthly_usd !== null;
  const limit = spend.monthly_usd;
  const used = key
    ? limit === null || limit === 0
      ? null
      : spend.spent_usd / limit
    : spend.used_percent === null
      ? null
      : spend.used_percent / 100;
  const share = used === null ? null : Math.min(1, used);
  return (
    <li className="flex min-h-12 items-center gap-4 px-4 py-2">
      <div className="min-w-0 flex-1">
        <div className="truncate text-sm">
          {plan ? planName(plan) : "Removed Plan"}
        </div>
        <div className="truncate text-xs text-faint">
          {plan ? planDetail(plan) : null}
        </div>
        <div className="truncate text-xs text-faint tabular-nums">
          {spend.requests === 0
            ? "No Requests This Month"
            : `${count(spend.requests)} ${spend.requests === 1 ? "Request" : "Requests"} · ${count(spend.tokens)} Tokens${key ? "" : ` · ${usd(spend.spent_usd)} At API Prices`} This Month`}
        </div>
      </div>
      <div className="w-36 shrink-0 text-right sm:w-44">
        <div className="text-xs tabular-nums">
          {key ? (
            <>
              <span className={cn(spend.reached ? "text-warning" : "text-foreground")}>
                {usd(spend.spent_usd)}
              </span>
              <span className="text-faint">
                {limit === null ? " · No Limit" : ` of ${usd(limit)}`}
              </span>
            </>
          ) : (
            <>
              <span className={cn(spend.reached ? "text-warning" : "text-foreground")}>
                {spend.used_percent === null
                  ? "Not Reported"
                  : `${Math.round(spend.used_percent)}% Used`}
              </span>
              <span className="text-faint">
                {spend.max_percent === null
                  ? " · No Limit"
                  : ` · Stops At ${spend.max_percent}%`}
              </span>
            </>
          )}
        </div>
        {share !== null ? (
          <span className="mt-1.5 block h-1 w-full overflow-hidden rounded-full bg-muted">
            <span
              className={cn(
                "block h-full rounded-full",
                spend.reached ? "bg-warning" : "bg-brand",
              )}
              style={{ width: `${share * 100}%` }}
            />
          </span>
        ) : null}
      </div>
    </li>
  );
}

function CopyRow({
  label,
  value,
  note,
}: {
  label: string;
  value: string;
  note?: string;
}) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    if (!(await copyTextToClipboard(value))) return;
    setCopied(true);
    window.setTimeout(() => setCopied(false), 2000);
  }
  return (
    <div className="flex min-h-10 flex-wrap items-center gap-x-4 border-b border-border py-1.5 last:border-b-0 sm:flex-nowrap">
      <dt className="w-full text-faint sm:w-36 sm:shrink-0">{label}</dt>
      <dd className="min-w-0 flex-1 truncate font-mono text-foreground">
        {value}
      </dd>
      {note ? <span className="shrink-0 text-warning">{note}</span> : null}
      <button
        type="button"
        aria-label={`Copy ${label}`}
        onClick={copy}
        className="inline-flex size-7 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
      >
        {copied ? (
          <Check className="size-3.5 text-brand" aria-hidden="true" />
        ) : (
          <Copy className="size-3.5" aria-hidden="true" />
        )}
      </button>
      <span role="status" className="sr-only">
        {copied ? `${label} copied` : ""}
      </span>
    </div>
  );
}

function EndpointDialog({
  endpoint,
  plans,
  onClose,
  onSaved,
}: {
  endpoint: PersonalEndpoint | null;
  plans: LinkPlan[];
  onClose: () => void;
  onSaved: (endpoint: PersonalEndpoint, key: string | null) => void;
}) {
  const [name, setName] = useState(endpoint?.app_name ?? "");
  // Plan or key id -> its limit as typed; empty for no limit.
  const [selected, setSelected] = useState<Map<string, string>>(
    () =>
      new Map(
        (endpoint?.credential_ids ?? []).map((id) => {
          const limit = endpoint?.limits.find(
            (entry) => entry.credential_id === id,
          );
          return [
            id,
            String(limit?.max_percent ?? limit?.monthly_usd ?? ""),
          ];
        }),
      ),
  );
  // A key's limit is dollars a month, and so is a plan's still limited in
  // dollars from before shares; any other plan's is a share of its quota.
  const dollars = (plan: LinkPlan) =>
    plan.kind === "api_key" ||
    (endpoint?.limits.some(
      (entry) => entry.credential_id === plan.id && entry.monthly_usd != null,
    ) ??
      false);
  const [agreed, setAgreed] = useState(endpoint !== null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const limitsValid = plans.every((plan) => {
    const value = selected.get(plan.id)?.trim() ?? "";
    if (value === "") return true;
    const amount = Number(value);
    return dollars(plan) ? amount >= 0 : amount > 0 && amount <= 100;
  });

  function toggle(id: string, on: boolean) {
    setSelected((current) => {
      const next = new Map(current);
      if (on) next.set(id, "");
      else next.delete(id);
      return next;
    });
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    setError(null);
    const chosen = plans.filter((plan) => selected.has(plan.id));
    const input = {
      name: name.trim(),
      credential_ids: chosen.map((plan) => plan.id),
      limits: chosen.flatMap((plan) => {
        const limit = selected.get(plan.id)!.trim();
        if (limit === "") return [];
        return [
          dollars(plan)
            ? { credential_id: plan.id, monthly_usd: Number(limit) }
            : { credential_id: plan.id, max_percent: Number(limit) },
        ];
      }),
    };
    try {
      if (endpoint) {
        onSaved(await updatePersonalEndpoint(endpoint.id, input), null);
      } else {
        const created = await createPersonalEndpoint(input);
        onSaved(created.grant, created.key);
      }
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }

  const title = endpoint ? "Edit Endpoint" : "Create Endpoint";
  // The same sheet as the Dari Link popup: the mark on top, one heading, the
  // plans as rows to tick, and one full-width button at the bottom.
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
          className={cn(
            DIALOG_CONTENT_CLASS,
            "flex max-h-[90vh] max-w-[400px] flex-col overflow-hidden p-0",
          )}
        >
          <div className="relative flex h-[52px] shrink-0 items-center justify-center border-b border-border">
            <img src="/logo-mark.svg" alt="" className="size-6" />
            <DialogPrimitive.Close asChild>
              <button
                type="button"
                aria-label="Close"
                disabled={saving}
                className="absolute right-3 top-2.5 inline-flex size-8 items-center justify-center rounded-md text-muted-foreground hover:bg-foreground/[0.06] hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                <X className="size-4" aria-hidden="true" />
              </button>
            </DialogPrimitive.Close>
          </div>
          <form onSubmit={save} className="flex min-h-0 flex-1 flex-col">
            <div className="min-h-0 flex-1 overflow-y-auto px-6 pb-4 pt-7">
              <div className="mb-5 flex items-center gap-1.5">
                <DialogPrimitive.Title className="text-xl font-medium leading-snug">
                  {title}
                </DialogPrimitive.Title>
                <HelpTooltip label={`About ${title}`}>
                  A subscription serves first; an API key serves its provider's
                  models when no chosen subscription can. A subscription stops
                  serving once its quota is used past its limit, by anything,
                  until the window resets; a key, once it spends its monthly
                  limit. Leave a limit empty for none.
                </HelpTooltip>
              </div>

              <label className="mb-5 block">
                <span className="mb-2 block text-xs text-faint">Name</span>
                <Input
                  value={name}
                  maxLength={120}
                  disabled={saving}
                  onChange={(event) => setName(event.target.value)}
                  placeholder="Cursor"
                  autoFocus
                />
              </label>

              <p className="mb-2 text-xs text-faint">Plans And Keys</p>
              {plans.length === 0 ? (
                <div className="rounded-md border border-border p-3 text-[13px] text-muted-foreground">
                  Connect a subscription or add an API key on the Credentials
                  tab first.
                </div>
              ) : (
                plans.map((plan) => {
                  const on = selected.has(plan.id);
                  return (
                    <div
                      key={plan.id}
                      className={cn(
                        "mb-2 rounded-md border transition-colors",
                        on
                          ? "border-foreground/40 bg-foreground/5"
                          : "border-border hover:bg-foreground/5",
                      )}
                    >
                      <label className="flex cursor-pointer items-center gap-3 p-3">
                        <span className="inline-flex size-5 shrink-0 items-center justify-center rounded-sm border border-input text-xs font-medium">
                          {planName(plan).trim().charAt(0).toUpperCase()}
                        </span>
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-sm font-medium">
                            {planName(plan)}
                          </span>
                          <span className="block truncate text-xs text-faint">
                            {planDetail(plan)}
                          </span>
                        </span>
                        <span className="relative inline-flex size-5 shrink-0">
                          <input
                            type="checkbox"
                            checked={on}
                            disabled={saving}
                            aria-label={`${planName(plan)} ${planDetail(plan)}`}
                            onChange={(event) =>
                              toggle(plan.id, event.target.checked)
                            }
                            className="peer absolute inset-0 m-0 cursor-pointer opacity-0"
                          />
                          <span
                            aria-hidden="true"
                            className={cn(
                              "pointer-events-none inline-flex size-5 items-center justify-center rounded-full border-[1.5px] transition-colors peer-focus-visible:ring-1 peer-focus-visible:ring-ring",
                              on
                                ? "border-foreground bg-foreground text-card"
                                : "border-foreground/25",
                            )}
                          >
                            {on ? <Check className="size-3" strokeWidth={3} /> : null}
                          </span>
                        </span>
                      </label>
                      {on ? (
                        <div className="flex items-center justify-between gap-3 border-t border-border px-3 py-2">
                          <span className="text-xs text-faint">
                            {dollars(plan) ? "Monthly Limit" : "Most Of Plan"}
                          </span>
                          <div className="relative w-28">
                            <span
                              className={cn(
                                "pointer-events-none absolute top-1/2 -translate-y-1/2 text-[13px] text-faint",
                                dollars(plan) ? "left-2.5" : "right-2.5",
                              )}
                            >
                              {dollars(plan) ? "$" : "%"}
                            </span>
                            <Input
                              aria-label={`${planName(plan)} ${dollars(plan) ? "Monthly Limit" : "Most Of Plan"}`}
                              inputMode="decimal"
                              placeholder="No Limit"
                              disabled={saving}
                              value={selected.get(plan.id) ?? ""}
                              onChange={(event) =>
                                setSelected((current) =>
                                  new Map(current).set(plan.id, event.target.value),
                                )
                              }
                              className={cn(
                                "h-8 text-[13px] tabular-nums",
                                dollars(plan) ? "pl-6" : "pr-6",
                              )}
                            />
                          </div>
                        </div>
                      ) : null}
                    </div>
                  );
                })
              )}

              {error ? (
                <div
                  role="alert"
                  className="mt-4 rounded-md border border-destructive/50 bg-destructive/10 p-3 text-[13px]"
                >
                  {error}
                </div>
              ) : null}
            </div>
            <div className="shrink-0 px-6 pb-6 pt-2">
              <Button
                type="submit"
                size="lg"
                className="w-full"
                disabled={
                  saving ||
                  !agreed ||
                  !name.trim() ||
                  selected.size === 0 ||
                  !limitsValid
                }
              >
                {saving ? (
                  <Loader2 className="mr-2 size-4 animate-spin" />
                ) : null}
                {endpoint ? "Save" : "Create Endpoint"}
              </Button>
              {endpoint ? null : (
                <label className="mt-4 flex cursor-pointer items-start gap-1.5 text-left text-[11px] leading-4 text-faint">
                  <Checkbox
                    checked={agreed}
                    disabled={saving}
                    onChange={(event) => setAgreed(event.target.checked)}
                    className="scale-75"
                  />
                  <span>{PERSONAL_USE_TERMS}</span>
                </label>
              )}
            </div>
          </form>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}
