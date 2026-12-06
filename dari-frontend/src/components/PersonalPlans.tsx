import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Laptop, Pencil, Plus, Trash2 } from "lucide-react";

import { AddKeySheet } from "@/components/AddKeySheet";
import {
  AddPlanSheet,
  SUBSCRIPTION_PROVIDERS,
  type SubscriptionProviderConfig,
} from "@/components/AddPlanSheet";
import {
  LinkAddRow,
  LinkAlert,
  LinkBadge,
  LinkIconButton,
  LinkLabel,
  LinkList,
  LinkMeter,
  LinkQuietButton,
  LinkRow,
  LinkRowButton,
} from "@/components/link-ui";
import { ProviderLogo } from "@/components/ProviderLogo";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Input } from "@/components/ui/input";
import type { SubscriptionOAuthProvider } from "@/lib/auth";
import {
  planName,
  windowLabel,
  type LinkDevice,
  type LinkPlan,
} from "@/lib/linkPlans";
import {
  listLinkDevices,
  listLinkGrants,
  listLinkPlans,
  removeLinkPlan,
  renameLinkDevice,
  type PersonalEndpoint,
} from "@/lib/personalEndpoint";
import { cn, errorMessage, formatDateTime, formatSince } from "@/lib/utils";

/**
 * The user's own plans and keys, as Link's Your Plans And Keys: each with
 * where it is, its usage, and how many apps use it, then their computers.
 * They belong to the user, so every organization lists the same ones.
 */
export function PersonalPlans({
  title,
  harnesses = false,
}: {
  title?: string;
  /** One row per coding agent, each with its plans and Add; no apps. */
  harnesses?: boolean;
} = {}) {
  const [plans, setPlans] = useState<LinkPlan[] | null>(null);
  const [devices, setDevices] = useState<LinkDevice[]>([]);
  const [grants, setGrants] = useState<PersonalEndpoint[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [removing, setRemoving] = useState<LinkPlan | null>(null);
  const [removeBusy, setRemoveBusy] = useState(false);
  const [removeError, setRemoveError] = useState<string | null>(null);
  // `?buy=<provider>`, from the usage-limit error, opens Add A Plan on it.
  const [searchParams, setSearchParams] = useSearchParams();
  const buy = SUBSCRIPTION_PROVIDERS.find(
    (config) => config.provider === searchParams.get("buy"),
  );
  // Add A Plan's sheet: the picker, one coding agent's connect step, or an
  // API key's.
  const [adding, setAdding] = useState<
    SubscriptionOAuthProvider | "pick" | "key" | null
  >(buy?.provider ?? null);

  useEffect(() => {
    let cancelled = false;
    Promise.all([listLinkPlans(), listLinkDevices(), listLinkGrants()])
      .then(([items, computers, connected]) => {
        if (cancelled) return;
        setPlans(items);
        setDevices(computers);
        setGrants(connected);
      })
      .catch((e) => {
        if (!cancelled) setError(errorMessage(e));
      });
    return () => {
      cancelled = true;
    };
  }, []);

  function askRemove(plan: LinkPlan) {
    setRemoveError(null);
    setRemoving(plan);
  }

  async function remove() {
    if (!removing) return;
    setRemoveBusy(true);
    setRemoveError(null);
    try {
      await removeLinkPlan(removing.id);
      setPlans(
        (current) =>
          current?.filter((plan) => plan.id !== removing.id) ?? current,
      );
      setRemoving(null);
    } catch (e) {
      setRemoveError(errorMessage(e));
    } finally {
      setRemoveBusy(false);
    }
  }

  function renamed(device: LinkDevice) {
    const rename = (item: LinkDevice) =>
      item.id === device.id ? device : item;
    setDevices((current) => current.map(rename));
    setPlans(
      (current) =>
        current?.map((plan) =>
          plan.device ? { ...plan, device: rename(plan.device) } : plan,
        ) ?? current,
    );
  }

  if (plans === null && !error) {
    return <div className="text-sm text-muted-foreground">Loading…</div>;
  }
  const listed = plans ?? [];
  return (
    <div>
      {title ? (
        // With nothing listed, Add A Plan sits close under it.
        <h2
          className={cn(
            "text-xl font-[550] leading-snug tracking-[-0.02em]",
            listed.length === 0 ? "mb-0" : "mb-5",
          )}
        >
          {title}
        </h2>
      ) : null}
      {error ? <LinkAlert>{error}</LinkAlert> : null}
      {harnesses ? (
        <>
          <LinkLabel>Subscriptions</LinkLabel>
          <LinkList>
            {byUse(
              SUBSCRIPTION_PROVIDERS.map((config) => ({
                config,
                plans: byUse(
                  listed.filter((plan) => plan.kind === config.provider),
                ),
              })),
            ).map(({ config, plans: connected }) => (
              <HarnessRows
                key={config.provider}
                config={config}
                plans={connected}
                onAdd={() => setAdding(config.provider)}
                onRemove={askRemove}
              />
            ))}
          </LinkList>
          <LinkLabel>API Keys</LinkLabel>
          <LinkList>
            {byUse(listed.filter((plan) => plan.kind === "api_key")).map(
              (plan) => (
                <PlanRow
                  key={plan.id}
                  plan={plan}
                  onRemove={() => askRemove(plan)}
                />
              ),
            )}
            <LinkAddRow onClick={() => setAdding("key")}>
              Add API Key
            </LinkAddRow>
          </LinkList>
        </>
      ) : (
        <>
          {listed.length === 0 ? null : (
            <LinkList>
              {listed.map((plan) => (
                <PlanRow
                  key={plan.id}
                  plan={plan}
                  apps={
                    grants.filter((grant) =>
                      grant.credential_ids.includes(plan.id),
                    ).length
                  }
                  onRemove={() => askRemove(plan)}
                />
              ))}
            </LinkList>
          )}
          <div className="mx-0.5 mt-2.5">
            <LinkQuietButton icon={Plus} onClick={() => setAdding("pick")}>
              Add A Plan
            </LinkQuietButton>
          </div>
        </>
      )}

      {devices.length > 0 ? (
        <>
          <LinkLabel>Your Computers</LinkLabel>
          <LinkList>
            {devices.map((device) => (
              <ComputerRow
                key={device.id}
                device={device}
                held={
                  listed.filter((plan) => plan.device?.id === device.id).length
                }
                onRenamed={renamed}
              />
            ))}
          </LinkList>
        </>
      ) : null}

      {adding === "key" ? (
        <AddKeySheet
          onClose={() => setAdding(null)}
          onAdded={(key) => {
            setPlans((current) => [...(current ?? []), key]);
            setAdding(null);
          }}
        />
      ) : adding ? (
        <AddPlanSheet
          provider={adding === "pick" ? null : adding}
          onPickKey={() => setAdding("key")}
          onClose={() => {
            setAdding(null);
            if (buy) {
              setSearchParams(
                (params) => {
                  params.delete("buy");
                  return params;
                },
                { replace: true },
              );
            }
          }}
        />
      ) : null}
      <ConfirmDialog
        open={removing !== null}
        onOpenChange={(open) => {
          if (!open && !removeBusy) setRemoving(null);
        }}
        title={`Remove ${removing ? planTitle(removing) : "Plan"}?`}
        description="Your endpoints and connected apps stop using it. An endpoint or app left with no plans or keys ends."
        confirmLabel="Remove"
        cancelLabel="Cancel"
        variant="destructive"
        confirming={removeBusy}
        onConfirm={remove}
        error={removeError}
      />
    </div>
  );
}

// When a plan, or the latest of a coding agent's plans, last served.
function lastUsed(item: LinkPlan | { plans: LinkPlan[] }): number {
  const plans = "plans" in item ? item.plans : [item];
  return Math.max(
    -1,
    ...plans.map((plan) =>
      plan.last_used_at ? Date.parse(plan.last_used_at) : 0,
    ),
  );
}

// Connected first, then the most recently used; otherwise as given.
function byUse<T extends LinkPlan | { plans: LinkPlan[] }>(items: T[]): T[] {
  return [...items].sort((a, b) => lastUsed(b) - lastUsed(a));
}

/** What Link calls a plan: "Claude", or "OpenAI API Key". */
export function planTitle(plan: LinkPlan): string {
  return plan.kind === "api_key" ? plan.plan : plan.title;
}

/** Its account or key, and the computer it is on. */
export function planDetail(plan: LinkPlan): string {
  const which =
    plan.kind === "api_key" ? plan.label : (plan.account_email ?? plan.label);
  return [which, plan.device ? `On ${plan.device.name}` : null]
    .filter(Boolean)
    .join(" · ");
}

/** A plan's mark and name, with an Offline badge when its computer is. */
export function PlanName({ plan }: { plan: LinkPlan }) {
  return (
    <>
      {planTitle(plan)}
      {plan.device && !plan.device.online ? (
        <LinkBadge>Offline</LinkBadge>
      ) : null}
    </>
  );
}

export function PlanLogo({ plan }: { plan: LinkPlan }) {
  return <ProviderLogo id={plan.provider ?? plan.kind} name={planName(plan)} />;
}

// A coding agent: its row with Add, and under it the plans connected for it.
function HarnessRows({
  config,
  plans,
  onAdd,
  onRemove,
}: {
  config: SubscriptionProviderConfig;
  plans: LinkPlan[];
  onAdd: () => void;
  onRemove: (plan: LinkPlan) => void;
}) {
  // Its plans come most recently used first.
  const used = plans[0]?.last_used_at;
  return (
    <>
      <LinkRow
        icon={<ProviderLogo id={config.provider} className="size-5" />}
        title={config.title}
        detail={
          plans.length === 0
            ? "Not connected"
            : used
              ? `Used ${formatSince(used).toLowerCase()}`
              : config.vendor
        }
        className="pr-3"
      >
        <LinkRowButton
          icon={Plus}
          onClick={onAdd}
          label={`Add ${config.title}`}
        >
          Add
        </LinkRowButton>
      </LinkRow>
      {plans.map((plan) => (
        <PlanRow
          key={plan.id}
          plan={plan}
          nested
          onRemove={() => onRemove(plan)}
        />
      ))}
    </>
  );
}

function PlanRow({
  plan,
  apps,
  nested = false,
  onRemove,
}: {
  plan: LinkPlan;
  // How many apps use it; unshown when not given.
  apps?: number;
  // Under its coding agent's row.
  nested?: boolean;
  onRemove: () => void;
}) {
  const now = Date.now();
  // Its most-used quota window now.
  const window = plan.usage
    .filter((item) => Date.parse(item.resets_at) > now)
    .sort((a, b) => b.utilization - a.utilization)[0];
  const held =
    plan.unavailable_until !== null && Date.parse(plan.unavailable_until) > now;
  const percent = window ? Math.round(window.utilization * 100) : null;
  return (
    <LinkRow
      icon={<PlanLogo plan={plan} />}
      title={
        plan.device ? (
          (plan.account_email ?? plan.label ?? planTitle(plan))
        ) : (
          <>
            <PlanName plan={plan} />
            {held ? <LinkBadge>At Limit</LinkBadge> : null}
          </>
        )
      }
      detail={
        plan.device ? (
          // Its computer as a badge, with a green dot when online, red when not.
          <span className={nested ? "-ml-1" : undefined}>
            {nested ? null : `${planTitle(plan)} `}
            <LinkBadge neutral>
              <span
                aria-hidden="true"
                className={cn(
                  "mr-1.5 inline-block size-1.5 rounded-full align-[1px]",
                  plan.device.online ? "bg-brand" : "bg-[#e5484d]",
                )}
              />
              <span className="sr-only">
                {plan.device.online ? "Online" : "Offline"}:{" "}
              </span>
              {plan.device.name}
            </LinkBadge>
            {held ? <LinkBadge>At Limit</LinkBadge> : null}
          </span>
        ) : (
          planDetail(plan)
        )
      }
      className={nested ? "pl-10" : undefined}
    >
      {window && percent !== null ? (
        <span
          className="hidden shrink-0 items-center gap-2 text-xs tabular-nums text-faint sm:flex"
          title={`Resets ${formatDateTime(window.resets_at)}`}
        >
          {windowLabel(window)}
          <LinkMeter
            percent={percent}
            label={`${planTitle(plan)} ${windowLabel(window)} Usage`}
            className="w-20"
          />
          <span
            className={
              percent >= 100
                ? "w-8 text-right text-[#e5484d]"
                : "w-8 text-right text-muted-foreground"
            }
          >
            {Math.min(100, percent)}%
          </span>
        </span>
      ) : held ? (
        <small className="shrink-0 text-xs text-faint">
          Resets {formatDateTime(plan.unavailable_until!)}
        </small>
      ) : null}
      {apps === undefined ? null : (
        <small className="w-12 shrink-0 text-right text-xs text-faint">
          {apps} {apps === 1 ? "app" : "apps"}
        </small>
      )}
      <LinkIconButton
        label={`Remove ${planTitle(plan)} ${planDetail(plan)}`}
        icon={Trash2}
        onClick={onRemove}
      />
    </LinkRow>
  );
}

// A computer: its name, which the user may change, the plans it holds, and
// whether it is online to serve them.
function ComputerRow({
  device,
  held,
  onRenamed,
}: {
  device: LinkDevice;
  held: number;
  onRenamed: (device: LinkDevice) => void;
}) {
  // The name being typed; null while not renaming.
  const [name, setName] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save() {
    if (name === null) return;
    setSaving(true);
    setError(null);
    try {
      onRenamed(await renameLinkDevice(device.id, name.trim()));
      setName(null);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }

  const icon = (
    <Laptop
      className="size-4 shrink-0 text-muted-foreground"
      aria-hidden="true"
    />
  );
  if (name !== null) {
    return (
      <form
        className="flex min-h-[52px] items-center gap-2.5 py-2 pl-3 pr-2"
        onSubmit={(event) => {
          event.preventDefault();
          void save();
        }}
      >
        {icon}
        <Input
          autoFocus
          value={name}
          maxLength={64}
          disabled={saving}
          aria-label={`Name For ${device.name}`}
          onChange={(event) => setName(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Escape") setName(null);
          }}
          className="h-8 flex-1 text-[13px]"
        />
        <Button type="submit" size="sm" disabled={saving} className="h-8">
          Save
        </Button>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          disabled={saving}
          className="h-8"
          onClick={() => setName(null)}
        >
          Cancel
        </Button>
        {error ? (
          <span role="alert" className="text-xs text-[#e5484d]">
            {error}
          </span>
        ) : null}
      </form>
    );
  }
  return (
    <LinkRow
      icon={icon}
      title={device.name}
      detail={`${held} ${held === 1 ? "plan" : "plans"}`}
    >
      {device.online ? (
        <LinkBadge ok>Online</LinkBadge>
      ) : (
        <LinkBadge>Offline</LinkBadge>
      )}
      <LinkIconButton
        label={`Rename ${device.name}`}
        icon={Pencil}
        onClick={() => setName(device.name)}
      />
    </LinkRow>
  );
}
