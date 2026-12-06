import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import {
  Check,
  ChevronRight,
  Copy,
  KeyRound,
  Loader2,
  Pencil,
  Plus,
} from "lucide-react";

import {
  LinkAlert,
  LinkBadge,
  LinkLimitInput,
  LinkList,
  LinkMeter,
  LinkPickRow,
  LinkQuietButton,
  LinkSheet,
  LinkTile,
} from "@/components/link-ui";
import {
  PlanLogo,
  PlanName,
  planDetail,
  planTitle,
} from "@/components/PersonalPlans";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Input } from "@/components/ui/input";
import { ROUTING_URL } from "@/lib/env";
import type { LinkPlan } from "@/lib/linkPlans";
import {
  createPersonalEndpoint,
  issuePersonalEndpointKey,
  listLinkGrants,
  listLinkPlans,
  revokeLinkGrant,
  updateLinkGrant,
  type EndpointLimits,
  type EndpointSpend,
  type PersonalEndpoint,
} from "@/lib/personalEndpoint";
import { cn, copyTextToClipboard, errorMessage } from "@/lib/utils";

const PERSONAL_USE_TERMS =
  "Only for me, in apps that take my key. Not for serving others.";

// Under a cent still shows it was spent.
const usd = (value: number) =>
  value > 0 && value < 0.005
    ? "<$0.01"
    : `$${value.toLocaleString(undefined, {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      })}`;

export type GrantKind = "endpoints" | "apps";

/** The user's endpoints: grants they made, named, called with their keys. */
export function PersonalEndpoints() {
  return <Grants kind="endpoints" />;
}

/** The user's grants of one kind, and the plans and keys they may share. */
export function useLinkGrants(kind: GrantKind) {
  const isEndpoints = kind === "endpoints";
  const [grants, setGrants] = useState<PersonalEndpoint[] | null>(null);
  const [plans, setPlans] = useState<LinkPlan[]>([]);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let cancelled = false;
    Promise.all([listLinkGrants(), listLinkPlans()])
      .then(([items, available]) => {
        if (cancelled) return;
        setGrants(items.filter((grant) => grant.endpoint === isEndpoints));
        setPlans(available);
      })
      .catch((e) => {
        if (!cancelled) setError(errorMessage(e));
      });
    return () => {
      cancelled = true;
    };
  }, [isEndpoints]);
  return {
    grants,
    plans,
    error,
    saved: (grant: PersonalEndpoint) =>
      setGrants((current) => {
        const list = current ?? [];
        return list.some((item) => item.id === grant.id)
          ? list.map((item) => (item.id === grant.id ? grant : item))
          : [...list, grant];
      }),
    revoked: (grantId: string) =>
      setGrants((current) =>
        (current ?? []).filter((item) => item.id !== grantId),
      ),
  };
}

/** One grant in Link's side list: its tile, name, and what it shares. */
export function GrantNavRow({
  grant,
  current,
  onSelect,
}: {
  grant: PersonalEndpoint;
  current: boolean;
  onSelect: () => void;
}) {
  return (
    <LinkNavRow
      current={current}
      onSelect={onSelect}
      tile={<LinkTile name={grant.app_name} />}
      title={grant.app_name}
      detail={grantSummary(grant)}
    />
  );
}

/** A row of Link's side list. */
export function LinkNavRow({
  current,
  onSelect,
  tile,
  title,
  detail,
}: {
  current: boolean;
  onSelect: () => void;
  tile: ReactNode;
  title: string;
  detail: string;
}) {
  return (
    <button
      type="button"
      aria-current={current ? "true" : undefined}
      onClick={onSelect}
      className={cn(
        "flex min-h-12 w-full items-center gap-3 rounded-md px-3 py-2.5 text-left transition-colors hover:bg-foreground/5 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring",
        current && "bg-foreground/5",
      )}
    >
      {tile}
      <span className="min-w-0 flex-1">
        <strong className="block truncate text-sm font-[550] leading-snug">
          {title}
        </strong>
        <small className="block truncate text-xs text-faint">{detail}</small>
      </span>
      <ChevronRight
        className="size-3.5 shrink-0 text-faint"
        aria-hidden="true"
      />
    </button>
  );
}

// The app's tabs: Link's Connected Apps in a card, the list down the side and
// the one picked beside it.
function Grants({ kind }: { kind: GrantKind }) {
  const isEndpoints = kind === "endpoints";
  const { grants, plans, error, saved, revoked } = useLinkGrants(kind);
  // `#<grant id>` opens that one, as Link's `manage_url` does.
  const [selectedId, setSelectedId] = useState(() =>
    window.location.hash.slice(1),
  );
  const [creating, setCreating] = useState(false);
  // The key just issued, shown once on its endpoint.
  const [issued, setIssued] = useState<{ id: string; key: string } | null>(
    null,
  );

  if (grants === null && !error) {
    return <div className="text-sm text-muted-foreground">Loading…</div>;
  }
  const listed = grants ?? [];
  const selected = listed.find((grant) => grant.id === selectedId) ?? listed[0];

  const create = (
    <LinkQuietButton icon={Plus} onClick={() => setCreating(true)}>
      Create Endpoint
    </LinkQuietButton>
  );
  return (
    <div>
      {error ? <LinkAlert>{error}</LinkAlert> : null}
      {
        <div className="flex min-h-[480px] max-w-[860px] flex-col overflow-hidden rounded-lg border border-border bg-card md:flex-row">
          <nav
            aria-label={isEndpoints ? "Endpoints" : "Connected Apps"}
            className="shrink-0 border-b border-border p-3 md:w-[280px] md:border-b-0 md:border-r"
          >
            {listed.length === 0 ? (
              <p className="px-3 py-1 text-[13px] leading-snug text-muted-foreground/80">
                {isEndpoints ? "0 endpoints" : NO_APPS}
              </p>
            ) : null}
            {listed.map((grant) => (
              <GrantNavRow
                key={grant.id}
                grant={grant}
                current={grant.id === selected?.id}
                onSelect={() => {
                  setSelectedId(grant.id);
                  window.history.replaceState(null, "", `#${grant.id}`);
                }}
              />
            ))}
            {isEndpoints ? <div className="mx-3 mt-2.5">{create}</div> : null}
          </nav>
          {selected ? (
            <GrantPane
              key={selected.id}
              grant={selected}
              kind={kind}
              plans={plans}
              issuedKey={issued?.id === selected.id ? issued.key : null}
              onIssued={(key) => setIssued({ id: selected.id, key })}
              onSaved={saved}
              onRevoked={() => revoked(selected.id)}
            />
          ) : null}
        </div>
      }

      {creating ? (
        <CreateEndpointSheet
          plans={plans}
          onClose={() => setCreating(false)}
          onCreated={(grant, key) => {
            saved(grant);
            setSelectedId(grant.id);
            setIssued({ id: grant.id, key });
            setCreating(false);
          }}
        />
      ) : null}
    </div>
  );
}

export const NO_APPS = "0 apps connected";

function grantSummary(grant: PersonalEndpoint): string {
  const shared = grant.credential_ids.length;
  const limited = grant.limits.filter(
    (limit) => limit.monthly_usd != null || limit.max_percent != null,
  ).length;
  return shared === 0
    ? "Shares nothing"
    : `${shared} shared${limited > 0 ? `, ${limited} limited` : ""}`;
}

// A key's limit is dollars a month, and so is a plan's still limited in
// dollars from before shares; any other plan's is a share of its quota.
function inDollars(
  plan: LinkPlan | undefined,
  spend: EndpointSpend | undefined,
) {
  return plan?.kind === "api_key" || (spend?.monthly_usd ?? null) !== null;
}

/**
 * One grant's pane, as Link's: what it shares, each one's use this month and
 * limit, typed in place; Add Plan Or Key; Save; and Disconnect. An endpoint
 * also takes a name and keys, and shows its base URLs.
 */
export function GrantPane({
  grant,
  kind,
  plans,
  issuedKey = null,
  onIssued = () => {},
  onSaved,
  onRevoked,
}: {
  grant: PersonalEndpoint;
  kind: GrantKind;
  plans: LinkPlan[];
  issuedKey?: string | null;
  onIssued?: (key: string) => void;
  onSaved: (grant: PersonalEndpoint) => void;
  onRevoked: () => void;
}) {
  const isEndpoint = kind === "endpoints";
  const plansById = new Map(plans.map((plan) => [plan.id, plan] as const));
  // Each shared plan's limit as typed; empty for none.
  const [limits, setLimits] = useState<Map<string, string>>(
    () =>
      new Map(
        grant.credential_ids.map((id) => {
          const limit = grant.limits.find(
            (entry) => entry.credential_id === id,
          );
          return [id, String(limit?.max_percent ?? limit?.monthly_usd ?? "")];
        }),
      ),
  );
  // An endpoint's name as typed; null while not renaming.
  const [name, setName] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sharing, setSharing] = useState(false);
  const [revoking, setRevoking] = useState(false);
  const [revokeError, setRevokeError] = useState<string | null>(null);

  function limitsFor(ids: string[]): EndpointLimits | null {
    const out: EndpointLimits = [];
    for (const id of ids) {
      const value = limits.get(id)?.trim() ?? "";
      if (value === "") continue;
      const amount = Number(value);
      const dollars = inDollars(
        plansById.get(id),
        grant.spend.find((entry) => entry.credential_id === id),
      );
      if (
        !Number.isFinite(amount) ||
        (dollars ? amount < 0 : amount <= 0 || amount > 100)
      ) {
        return null;
      }
      out.push(
        dollars
          ? { credential_id: id, monthly_usd: amount }
          : { credential_id: id, max_percent: amount },
      );
    }
    return out;
  }

  async function update(wanted: string[]) {
    // A plan its computer dropped is no longer the user's to share; saving
    // lets it go, rather than failing on it.
    const owned = new Set(plans.map((plan) => plan.id));
    const credentialIds = wanted.filter((id) => owned.has(id));
    if (credentialIds.length === 0) {
      setError(
        isEndpoint
          ? "Nothing it shared is left. Add a plan or key, or delete the endpoint."
          : "Nothing it shared is left. Add a plan or key, or disconnect it.",
      );
      return false;
    }
    const checked = limitsFor(credentialIds);
    if (checked === null) {
      setError(
        "Each plan limit is a percent above 0 and at most 100, and each key limit a dollar amount; leave it empty for none.",
      );
      return false;
    }
    setBusy(true);
    setError(null);
    try {
      onSaved(
        await updateLinkGrant(grant.id, {
          credential_ids: credentialIds,
          limits: checked,
          ...(isEndpoint && name !== null ? { name: name.trim() } : {}),
        }),
      );
      setName(null);
      return true;
    } catch (e) {
      setError(errorMessage(e));
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function newKey() {
    setBusy(true);
    setError(null);
    try {
      onIssued(await issuePersonalEndpointKey(grant.id));
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  async function revoke() {
    setBusy(true);
    setRevokeError(null);
    try {
      await revokeLinkGrant(grant.id);
      setRevoking(false);
      onRevoked();
    } catch (e) {
      setRevokeError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  const shares = grant.credential_ids.length > 0;
  const saves = shares || name !== null;
  const unshared = plans.filter(
    (plan) => !grant.credential_ids.includes(plan.id),
  );
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        void update(grant.credential_ids);
      }}
      className="flex min-w-0 flex-1 flex-col"
    >
      <div className="min-h-0 flex-1 overflow-y-auto px-6 pb-4 pt-7">
        {name === null ? (
          <h2 className="mb-5 flex items-center gap-1.5 text-xl font-[550] leading-snug tracking-[-0.02em]">
            <span className="min-w-0 truncate">{grant.app_name}</span>
            {isEndpoint ? (
              <button
                type="button"
                aria-label={`Rename ${grant.app_name}`}
                onClick={() => setName(grant.app_name)}
                className="inline-flex size-7 items-center justify-center rounded-md text-faint hover:bg-foreground/[0.06] hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                <Pencil className="size-3.5" aria-hidden="true" />
              </button>
            ) : null}
          </h2>
        ) : (
          <Input
            autoFocus
            value={name}
            maxLength={120}
            disabled={busy}
            aria-label="Name"
            onChange={(event) => setName(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Escape") setName(null);
            }}
            className="mb-5 h-9 text-base"
          />
        )}
        {error ? <LinkAlert>{error}</LinkAlert> : null}

        {shares ? (
          <LinkList>
            <div className="flex min-h-8 items-center gap-2.5 py-1.5 pl-[38px] pr-3 text-xs text-faint">
              <span className="flex-1">Plan Or Key</span>
              <span className="hidden w-[132px] sm:block">Used</span>
              <span className="w-24 text-right">Limit</span>
            </div>
            {grant.credential_ids.map((id) => {
              const plan = plansById.get(id);
              const spend = grant.spend.find(
                (entry) => entry.credential_id === id,
              );
              const dollars = inDollars(plan, spend);
              return (
                <label
                  key={id}
                  className="flex min-h-[52px] cursor-text items-center gap-2.5 px-3 py-2"
                >
                  {plan ? (
                    <PlanLogo plan={plan} />
                  ) : (
                    <span className="size-4 shrink-0" />
                  )}
                  <span className="min-w-0 flex-1">
                    <strong className="block truncate text-[13px] font-[550] leading-snug">
                      {plan ? <PlanName plan={plan} /> : "Removed Plan"}
                    </strong>
                    <small className="block truncate text-xs text-faint">
                      {[
                        plan ? planDetail(plan) : null,
                        spend?.reached ? "at the limit" : null,
                      ]
                        .filter(Boolean)
                        .join(", ")}
                    </small>
                  </span>
                  <Used spend={spend} dollars={dollars} />
                  <LinkLimitInput
                    dollars={dollars}
                    value={limits.get(id) ?? ""}
                    disabled={busy}
                    label={`${plan ? planTitle(plan) : "Plan"} ${dollars ? "Monthly Limit ($)" : "Most Of Plan (%)"}`}
                    onChange={(value) =>
                      setLimits((current) => new Map(current).set(id, value))
                    }
                  />
                </label>
              );
            })}
          </LinkList>
        ) : (
          <p className="text-sm text-muted-foreground">Shares nothing.</p>
        )}
        <div className="mx-0.5 mt-2.5 flex gap-4">
          <LinkQuietButton
            icon={Plus}
            onClick={() => setSharing(true)}
            disabled={busy}
          >
            Add Plan Or Key
          </LinkQuietButton>
          {isEndpoint ? (
            <LinkQuietButton
              icon={KeyRound}
              onClick={() => void newKey()}
              disabled={busy}
            >
              New Key
            </LinkQuietButton>
          ) : null}
        </div>

        {isEndpoint ? (
          <dl className="mt-6 text-xs">
            <CopyRow label="OpenAI Base URL" value={`${ROUTING_URL}/v1`} />
            <CopyRow label="Anthropic Base URL" value={ROUTING_URL} />
            {issuedKey ? (
              <CopyRow label="API Key" value={issuedKey} note="Shown Once" />
            ) : null}
          </dl>
        ) : null}
      </div>

      {/* Save first, so Enter in a limit field saves rather than disconnects. */}
      <div className="shrink-0 px-6 pb-6 pt-2">
        {saves ? (
          <Button
            type="submit"
            size="lg"
            className="h-11 w-full text-[15px]"
            disabled={busy}
          >
            {busy ? <Loader2 className="mr-2 size-4 animate-spin" /> : null}
            Save
          </Button>
        ) : null}
        <button
          type="button"
          disabled={busy}
          onClick={() => {
            setRevokeError(null);
            setRevoking(true);
          }}
          className={cn(
            saves
              ? "mx-auto mt-3 block px-2 py-1 text-[13px] text-muted-foreground hover:text-foreground hover:underline hover:underline-offset-[3px]"
              : "h-9 w-full rounded-md border border-input text-sm font-[550] hover:border-foreground/40 hover:bg-foreground/5",
          )}
        >
          {isEndpoint ? "Delete Endpoint" : "Disconnect"}
        </button>
      </div>

      {sharing ? (
        <ShareSheet
          appName={grant.app_name}
          plans={unshared}
          busy={busy}
          onClose={() => setSharing(false)}
          onShare={async (ids) => {
            if (await update([...grant.credential_ids, ...ids]))
              setSharing(false);
          }}
        />
      ) : null}
      <ConfirmDialog
        open={revoking}
        onOpenChange={(open) => {
          if (!open && !busy) setRevoking(false);
        }}
        title={`${isEndpoint ? "Delete" : "Disconnect"} ${grant.app_name}?`}
        description={
          isEndpoint
            ? "Apps using its keys stop working."
            : "It can no longer use your plans and keys."
        }
        confirmLabel={isEndpoint ? "Delete" : "Disconnect"}
        cancelLabel="Cancel"
        variant="destructive"
        confirming={busy}
        onConfirm={revoke}
        error={revokeError}
      />
    </form>
  );
}

// What a plan or key was used for this month: a key's dollars, a plan's share
// of its quota.
function Used({
  spend,
  dollars,
}: {
  spend: EndpointSpend | undefined;
  dollars: boolean;
}) {
  if (dollars) {
    return (
      <span className="hidden w-[132px] shrink-0 text-xs tabular-nums text-faint sm:block">
        <span className="text-muted-foreground">
          {usd(spend?.spent_usd ?? 0)}
        </span>{" "}
        this month
      </span>
    );
  }
  const percent = spend?.used_percent;
  if (percent == null) {
    return (
      <span className="hidden w-[132px] shrink-0 text-xs text-faint sm:block">
        Not reported
      </span>
    );
  }
  return (
    <span className="hidden w-[132px] shrink-0 items-center gap-2 text-xs tabular-nums sm:flex">
      <LinkMeter
        percent={percent}
        tick={spend?.max_percent}
        label="Quota Used"
        className="flex-1"
      />
      <span
        className={cn(
          "w-[30px] text-right",
          percent >= 100 ? "text-[#e5484d]" : "text-muted-foreground",
        )}
      >
        {Math.min(100, Math.round(percent))}%
      </span>
    </span>
  );
}

// Link's Add Plan Or Key: the user's other plans and keys, ticked to share.
function ShareSheet({
  appName,
  plans,
  busy,
  onClose,
  onShare,
}: {
  appName: string;
  plans: LinkPlan[];
  busy: boolean;
  onClose: () => void;
  onShare: (ids: string[]) => void;
}) {
  const [picked, setPicked] = useState<Set<string>>(new Set());
  return (
    <LinkSheet
      title={`Share With ${appName}`}
      onClose={onClose}
      busy={busy}
      onSubmit={(event) => {
        event.preventDefault();
        event.stopPropagation();
        onShare([...picked]);
      }}
      footer={
        plans.length > 0 ? (
          <Button
            type="submit"
            size="lg"
            className="h-11 w-full text-[15px]"
            disabled={busy || picked.size === 0}
          >
            {busy ? <Loader2 className="mr-2 size-4 animate-spin" /> : null}
            Share
          </Button>
        ) : null
      }
    >
      {plans.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          It already has every plan and key you have. Add another under Your
          Plans And Keys.
        </p>
      ) : (
        plans.map((plan) => (
          <LinkPickRow
            key={plan.id}
            icon={<PlanLogo plan={plan} />}
            title={planTitle(plan)}
            detail={planDetail(plan)}
            checked={picked.has(plan.id)}
            disabled={busy}
            onChange={(on) =>
              setPicked((current) => {
                const next = new Set(current);
                if (on) next.add(plan.id);
                else next.delete(plan.id);
                return next;
              })
            }
          />
        ))
      )}
    </LinkSheet>
  );
}

function CreateEndpointSheet({
  plans,
  onClose,
  onCreated,
}: {
  plans: LinkPlan[];
  onClose: () => void;
  onCreated: (grant: PersonalEndpoint, key: string) => void;
}) {
  const [name, setName] = useState("");
  // Plan or key id -> its limit as typed; empty for no limit.
  const [selected, setSelected] = useState<Map<string, string>>(new Map());
  const [agreed, setAgreed] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const dollars = (plan: LinkPlan) => plan.kind === "api_key";
  const limitsValid = plans.every((plan) => {
    const value = selected.get(plan.id)?.trim() ?? "";
    if (value === "") return true;
    const amount = Number(value);
    return dollars(plan) ? amount >= 0 : amount > 0 && amount <= 100;
  });

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    setError(null);
    const chosen = plans.filter((plan) => selected.has(plan.id));
    try {
      const created = await createPersonalEndpoint({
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
      });
      onCreated(created.grant, created.key);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }

  return (
    <LinkSheet
      title="Create Endpoint"
      help="A subscription serves first; an API key serves its provider's models when no chosen subscription can. A subscription stops serving once its quota is used past its limit, by anything, until the window resets; a key, once it spends its monthly limit. Leave a limit empty for none."
      onClose={onClose}
      busy={saving}
      onSubmit={save}
      footer={
        <>
          <Button
            type="submit"
            size="lg"
            className="h-11 w-full text-[15px]"
            disabled={
              saving ||
              !agreed ||
              !name.trim() ||
              selected.size === 0 ||
              !limitsValid
            }
          >
            {saving ? <Loader2 className="mr-2 size-4 animate-spin" /> : null}
            Create Endpoint
          </Button>
          <label className="mt-4 flex cursor-pointer items-start gap-1.5 text-left text-[11px] leading-4 text-faint">
            <Checkbox
              checked={agreed}
              disabled={saving}
              onChange={(event) => setAgreed(event.target.checked)}
              className="scale-75"
            />
            <span>{PERSONAL_USE_TERMS}</span>
          </label>
        </>
      }
    >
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
        <p className="text-sm text-muted-foreground">
          Connect a subscription or add an API key first.
        </p>
      ) : (
        plans.map((plan) => (
          <LinkPickRow
            key={plan.id}
            icon={<PlanLogo plan={plan} />}
            title={planTitle(plan)}
            detail={planDetail(plan)}
            checked={selected.has(plan.id)}
            disabled={saving}
            onChange={(on) =>
              setSelected((current) => {
                const next = new Map(current);
                if (on) next.set(plan.id, "");
                else next.delete(plan.id);
                return next;
              })
            }
          >
            <div className="flex items-center justify-between gap-3">
              <span className="text-xs text-faint">
                {dollars(plan) ? "Monthly Limit" : "Most Of Plan"}
              </span>
              <LinkLimitInput
                dollars={dollars(plan)}
                value={selected.get(plan.id) ?? ""}
                disabled={saving}
                label={`${planTitle(plan)} ${dollars(plan) ? "Monthly Limit" : "Most Of Plan"}`}
                onChange={(value) =>
                  setSelected((current) => new Map(current).set(plan.id, value))
                }
              />
            </div>
          </LinkPickRow>
        ))
      )}
      {error ? (
        <div className="mt-4">
          <LinkAlert>{error}</LinkAlert>
        </div>
      ) : null}
    </LinkSheet>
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
    <div className="mb-2 flex items-center gap-2 rounded-lg border border-border bg-foreground/[0.03] py-1 pl-3 pr-1">
      <dt className="w-32 shrink-0 text-faint">{label}</dt>
      <dd className="min-w-0 flex-1 truncate font-mono leading-7 text-foreground">
        {value}
      </dd>
      {note ? <LinkBadge>{note}</LinkBadge> : null}
      <button
        type="button"
        aria-label={`Copy ${label}`}
        onClick={copy}
        className="inline-flex size-7 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-foreground/[0.06] hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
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
