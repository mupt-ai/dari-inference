import { useState, type FormEvent } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { useSearchParams } from "react-router-dom";
import {
  CircleCheck,
  CreditCard,
  ExternalLink,
  Loader2,
  MoreHorizontal,
  Pencil,
  Plus,
  RefreshCw,
  Unplug,
} from "lucide-react";

import { HelpTooltip } from "@/components/EvalFormSections";
import {
  SUBSCRIPTION_PROVIDERS,
  SubscriptionConnectDialog,
  subscriptionProvider,
  type SubscriptionConnectTarget,
  type SubscriptionProviderConfig,
} from "@/components/SubscriptionConnectDialog";
import { Button } from "@/components/ui/button";
import {
  DIALOG_CONTENT_CLASS,
  DIALOG_OVERLAY_CLASS,
} from "@/components/ui/dialog-classes";
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { SubscriptionLogo } from "@/components/SubscriptionLogo";
import {
  markCredentialAvailable,
  renameSubscription,
  setSubscriptionAutoReset,
  type LocalSubscription,
  type OrganizationCredential,
  type SubscriptionModelHold,
  type SubscriptionUsage,
  type SubscriptionUsageWindow,
} from "@/lib/auth";
import { cn, errorMessage, formatDate, formatDateTime } from "@/lib/utils";

type SubscriptionCredentialsProps = {
  organizationId: string;
  credentials: OrganizationCredential[];
  // Plans on the user's own gateways, shown read-only beside hosted ones.
  localSubscriptions?: LocalSubscription[];
  disabled?: boolean;
  onSaved: (credential: OrganizationCredential) => void;
  onRequestRemove: (credential: OrganizationCredential) => void;
  onInfo: (message: string) => void;
  // A plan connected on the user's computer appeared; the list reads again.
  onLocalConnected?: () => void;
};

// The user's name for a subscription, else its account email, else its plan
// numbered in connection order.
export function subscriptionTitle(
  credential: OrganizationCredential,
  position = 0,
): string {
  if (credential.label) return credential.label;
  if (credential.safe_metadata.account_email) {
    return credential.safe_metadata.account_email;
  }
  const title = credential.oauth_provider
    ? subscriptionProvider(credential.oauth_provider).title
    : "Subscription";
  return position > 0 ? `${title} ${position + 1}` : title;
}

export function SubscriptionCredentials({
  organizationId,
  credentials,
  localSubscriptions = [],
  disabled = false,
  onSaved,
  onRequestRemove,
  onInfo,
  onLocalConnected,
}: SubscriptionCredentialsProps) {
  const [connecting, setConnecting] =
    useState<SubscriptionConnectTarget | null>(null);
  const [renaming, setRenaming] = useState<OrganizationCredential | null>(null);
  // `?buy=<provider>` links here from the usage-limit error.
  const [searchParams, setSearchParams] = useSearchParams();
  const buying = SUBSCRIPTION_PROVIDERS.find(
    (config) => config.buyUrl && config.provider === searchParams.get("buy"),
  );
  function setBuying(config: SubscriptionProviderConfig | null) {
    setSearchParams(
      (params) => {
        if (config) params.set("buy", config.provider);
        else params.delete("buy");
        return params;
      },
      { replace: true },
    );
  }
  const groups = SUBSCRIPTION_PROVIDERS.map((config) => ({
    config,
    // Connection order is the order routing switches through.
    subscriptions: credentials
      .filter(
        (credential) =>
          credential.credential_scope === "user" &&
          credential.oauth_provider === config.provider,
      )
      .sort((left, right) => left.created_at.localeCompare(right.created_at)),
    local: localSubscriptions.filter(
      (subscription) => subscription.provider === config.provider,
    ),
  }));

  return (
    <div className="space-y-4">
      <h2 className="inline-flex items-center gap-1.5 text-base font-medium">
        Personal Subscriptions
        <HelpTooltip label="About personal subscriptions">
          A model tries its maker's plan first, then your other plans that
          serve it. Of each kind, Dari uses one plan at a time and switches to
          the next when it hits a usage limit.
        </HelpTooltip>
      </h2>

      <div className="space-y-2">
        {groups.map(({ config, subscriptions, local }) => (
          <section
            key={config.provider}
            aria-label={`${config.title} Subscriptions`}
            className="border border-border bg-card"
          >
            <div
              className={cn(
                "flex items-center justify-between gap-3 px-3 py-2",
                subscriptions.length + local.length > 0 &&
                  "border-b border-border",
              )}
            >
              <div className="flex min-w-0 items-center gap-2">
                <SubscriptionLogo
                  provider={config.provider}
                  className="text-muted-foreground"
                />
                <h3 className="text-sm text-foreground">
                  {config.title}
                </h3>
                {subscriptions.length + local.length === 0 ? (
                  <span className="text-xs text-muted-foreground">
                    Not Connected
                  </span>
                ) : null}
              </div>
              <div className="flex shrink-0 items-center gap-2">
                {config.buyUrl ? (
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    disabled={disabled}
                    onClick={() => setBuying(config)}
                    aria-label={`Buy ${config.title} Subscription`}
                    className="h-6 px-2 text-xs"
                  >
                    <CreditCard className="mr-1 size-3" aria-hidden="true" />
                    Buy
                  </Button>
                ) : null}
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={disabled}
                  onClick={() =>
                    setConnecting({ mode: "add", provider: config.provider })
                  }
                  aria-label={`Add ${config.title} Subscription`}
                  className="h-6 px-2 text-xs"
                >
                  <Plus className="mr-1 size-3" aria-hidden="true" />
                  Add
                </Button>
              </div>
            </div>
            <ul className="divide-y divide-border">
              {subscriptions.map((credential, index) => (
                <SubscriptionRow
                  key={credential.id}
                  organizationId={organizationId}
                  credential={credential}
                  displayName={subscriptionTitle(credential, index)}
                  disabled={disabled}
                  onSaved={onSaved}
                  onInfo={onInfo}
                  onRename={() => setRenaming(credential)}
                  onReconnect={(displayName) =>
                    setConnecting({
                      mode: "reconnect",
                      credential,
                      displayName,
                    })
                  }
                  onRequestRemove={() => onRequestRemove(credential)}
                />
              ))}
              {local.map((subscription) => (
                <LocalSubscriptionRow
                  key={subscription.id}
                  subscription={subscription}
                  title={config.title}
                />
              ))}
            </ul>
          </section>
        ))}
      </div>

      {buying && !connecting ? (
        <BuySubscriptionDialog
          config={buying}
          onClose={() => setBuying(null)}
          onConnect={() => {
            setBuying(null);
            setConnecting({ mode: "add", provider: buying.provider });
          }}
        />
      ) : null}
      {connecting ? (
        <SubscriptionConnectDialog
          organizationId={organizationId}
          target={connecting}
          onClose={() => setConnecting(null)}
          onSaved={onSaved}
          onInfo={onInfo}
          onLocalConnected={onLocalConnected}
        />
      ) : null}
      {renaming ? (
        <RenameSubscriptionDialog
          key={renaming.id}
          organizationId={organizationId}
          credential={renaming}
          onClose={() => setRenaming(null)}
          onSaved={onSaved}
        />
      ) : null}
    </div>
  );
}

type SubscriptionRowProps = {
  organizationId: string;
  credential: OrganizationCredential;
  displayName: string;
  // Another subscription for the same plan is connected, so the row says
  // whether routing uses this one now.
  disabled: boolean;
  onSaved: (credential: OrganizationCredential) => void;
  onInfo: (message: string) => void;
  onRename: () => void;
  onReconnect: (displayName: string) => void;
  onRequestRemove: () => void;
};

function SubscriptionRow({
  organizationId,
  credential,
  displayName,
  disabled,
  onSaved,
  onInfo,
  onRename,
  onReconnect,
  onRequestRemove,
}: SubscriptionRowProps) {
  const [saving, setSaving] = useState(false);
  const heldUntil = activeUnavailableUntil(credential);
  const modelHolds = activeModelHolds(credential.model_holds);
  const {
    account_email: accountEmail,
    plan,
    renews_at: renewsAt,
    workspace_name: workspaceName,
  } = credential.safe_metadata;
  const billingUrl = credential.oauth_provider
    ? subscriptionProvider(credential.oauth_provider).billingUrl
    : undefined;
  const details = [
    accountEmail && accountEmail !== displayName ? accountEmail : null,
    renewsAt && Date.parse(renewsAt) > Date.now()
      ? `Renews ${formatDate(renewsAt)}`
      : null,
    credential.last_used_at
      ? `Used ${formatDateTime(credential.last_used_at)}`
      : "Never Used",
  ].filter(Boolean);

  async function update(
    action: () => Promise<OrganizationCredential>,
    message: string,
  ) {
    setSaving(true);
    try {
      onSaved(await action());
      onInfo(message);
    } catch (error) {
      onInfo(errorMessage(error));
    } finally {
      setSaving(false);
    }
  }

  const resetPool =
    credential.oauth_provider === "openai_codex" ? "Codex" : "Claude Code";
  const limits = usageLimits(
    activeWindows(credential.usage),
    heldUntil ? credential.unavailable_reason : null,
    modelHolds,
  );

  return (
    <li className="px-3 py-3 transition-colors hover:bg-muted/30">
      <div className="flex items-center gap-4">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="truncate text-sm font-medium text-foreground">
              {displayName}
            </span>
            {credential.auto_redeem_resets ? (
              <span className="rounded-sm border border-border px-1.5 py-px text-xs text-faint">
                Banked Resets
              </span>
            ) : null}
            {plan || workspaceName ? (
              <span
                className="max-w-56 truncate rounded-sm border border-border px-1.5 py-px text-xs text-faint"
                title={workspaceName}
              >
                {[plan ? `${plan} Plan` : null, workspaceName]
                  .filter(Boolean)
                  .join(" · ")}
              </span>
            ) : null}
          </div>
          <p className="mt-1 truncate text-xs text-muted-foreground">
            {details.join(" · ")}
          </p>
        </div>

        {/* Non-modal so a dialog opened from an item keeps pointer events. */}
        <DropdownMenu modal={false}>
          <DropdownMenuTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              size="icon"
              disabled={disabled || saving}
              className="size-7"
              aria-label={`Manage ${displayName}`}
            >
              {saving ? (
                <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <MoreHorizontal className="size-3.5" aria-hidden="true" />
              )}
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="min-w-48 text-xs">
            <DropdownMenuItem onSelect={onRename}>
              <Pencil className="size-3.5" aria-hidden="true" />
              Rename
            </DropdownMenuItem>
            {billingUrl ? (
              <DropdownMenuItem asChild>
                <a
                  href={billingUrl}
                  target="_blank"
                  rel="noreferrer"
                  title={`Opens ${accountEmail ?? "this account"}'s plan settings. Sign in with that account if another is open.`}
                >
                  <CreditCard className="size-3.5" aria-hidden="true" />
                  Manage Plan
                </a>
              </DropdownMenuItem>
            ) : null}
            <DropdownMenuItem onSelect={() => onReconnect(displayName)}>
              <RefreshCw className="size-3.5" aria-hidden="true" />
              Reconnect
            </DropdownMenuItem>
            {heldUntil || modelHolds.length > 0 ? (
              <DropdownMenuItem
                onSelect={() =>
                  update(
                    () =>
                      markCredentialAvailable(organizationId, credential.name),
                    `${displayName} marked available.`,
                  )
                }
              >
                <CircleCheck className="size-3.5" aria-hidden="true" />
                Mark Available
              </DropdownMenuItem>
            ) : null}
            {credential.oauth_provider === "openai_codex" ||
            credential.oauth_provider === "anthropic_claude_code" ? (
              <DropdownMenuCheckboxItem
                checked={credential.auto_redeem_resets}
                title={`When every ${resetPool} subscription is exhausted, spend one of this account's banked resets instead of waiting.`}
                onCheckedChange={(enabled) =>
                  update(
                    () =>
                      setSubscriptionAutoReset(
                        organizationId,
                        credential.name,
                        enabled,
                      ),
                    enabled
                      ? `${displayName} will use banked resets when every ${resetPool} subscription is exhausted.`
                      : `${displayName} will not use banked resets.`,
                  )
                }
              >
                Use Banked Resets
              </DropdownMenuCheckboxItem>
            ) : null}
            <DropdownMenuSeparator />
            <DropdownMenuItem
              onSelect={onRequestRemove}
              className="text-destructive focus:text-destructive"
            >
              <Unplug className="size-3.5" aria-hidden="true" />
              Disconnect
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
      <UsageLimits limits={limits} />
    </li>
  );
}

// The CLI names for plans a user's own gateway runs.
// A plan the user's own gateway holds and runs: Dari shows what it reports
// and manages nothing here.
function LocalSubscriptionRow({
  subscription,
  title,
}: {
  subscription: LocalSubscription;
  title: string;
}) {
  const heldUntil =
    subscription.unavailable_until &&
    Date.parse(subscription.unavailable_until) > Date.now()
      ? subscription.unavailable_until
      : null;
  const modelHolds = activeModelHolds(subscription.model_holds);
  const displayName = subscription.label ?? subscription.account_email ?? title;
  const details = [
    subscription.account_email && subscription.account_email !== displayName
      ? subscription.account_email
      : null,
    subscription.last_used_at
      ? `Used ${formatDateTime(subscription.last_used_at)}`
      : "Never Used",
  ].filter(Boolean);
  const cliName = subscriptionProvider(subscription.provider).cliName;
  const limits = usageLimits(
    activeWindows(subscription.usage),
    heldUntil ? subscription.unavailable_reason : null,
    modelHolds,
  );
  return (
    <li className="px-3 py-3 transition-colors hover:bg-muted/30">
      <div className="flex items-center gap-4">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="truncate text-sm font-medium text-foreground">
              {displayName}
            </span>
            <span className="max-w-56 truncate rounded-sm border border-border px-1.5 py-px text-xs text-faint">
              On {subscription.gateway_name}
            </span>
            {subscription.plan ? (
              <span className="max-w-56 truncate rounded-sm border border-border px-1.5 py-px text-xs text-faint">
                {subscription.plan} Plan
              </span>
            ) : null}
          </div>
          <p className="mt-1 truncate text-xs text-muted-foreground">
            {details.join(" · ")}
          </p>
        </div>
        <HelpTooltip label={`Manage ${displayName}`}>
          This plan runs on {subscription.gateway_name}, which keeps its token;
          Dari never sees it. Manage it there with{" "}
          <code>dari subscription</code>; add another with{" "}
          <code>dari accounts subscription connect {cliName}</code>.
        </HelpTooltip>
      </div>
      <UsageLimits limits={limits} />
    </li>
  );
}

// Each subscription needs its own vendor account: subscribe one at the vendor,
// then connect it. The next step is the highlighted one.
function BuySubscriptionDialog({
  config,
  onClose,
  onConnect,
}: {
  config: SubscriptionProviderConfig;
  onClose: () => void;
  onConnect: () => void;
}) {
  const [opened, setOpened] = useState(false);
  const step = "flex items-center gap-3 px-4 py-3 text-sm";
  const number = "w-3 text-xs text-muted-foreground";
  return (
    <DialogPrimitive.Root
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className={DIALOG_OVERLAY_CLASS} />
        <DialogPrimitive.Content
          aria-describedby={undefined}
          className={cn(DIALOG_CONTENT_CLASS, "max-w-sm overflow-hidden p-0")}
        >
          <div className="border-b border-border px-4 py-3">
            <div className="inline-flex items-center gap-1.5">
              <DialogPrimitive.Title className="text-sm font-medium">
                Add {config.title} Subscription
              </DialogPrimitive.Title>
              <HelpTooltip label={`About ${config.title} Subscriptions`}>
                Use a new {config.vendor} account.
              </HelpTooltip>
            </div>
          </div>
          <ol className="divide-y divide-border">
            <li className={step}>
              <span className={number}>1</span>
              <span className="flex-1">Subscribe</span>
              <Button
                asChild
                variant={opened ? "outline" : "default"}
                size="sm"
                className="w-28"
              >
                <a
                  href={config.buyUrl}
                  target="_blank"
                  rel="noreferrer"
                  onClick={() => setOpened(true)}
                >
                  {config.vendor}
                  <ExternalLink className="ml-1.5 size-3" aria-hidden="true" />
                </a>
              </Button>
            </li>
            <li className={step}>
              <span className={number}>2</span>
              <span className="flex-1">Connect</span>
              <Button
                type="button"
                variant={opened ? "default" : "outline"}
                size="sm"
                className="w-28"
                onClick={onConnect}
              >
                Connect
              </Button>
            </li>
          </ol>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

function RenameSubscriptionDialog({
  organizationId,
  credential,
  onClose,
  onSaved,
}: {
  organizationId: string;
  credential: OrganizationCredential;
  onClose: () => void;
  onSaved: (credential: OrganizationCredential) => void;
}) {
  const [label, setLabel] = useState(credential.label ?? "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    setError(null);
    try {
      onSaved(
        await renameSubscription(organizationId, credential.name, label.trim()),
      );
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
                  Rename Subscription
                </DialogPrimitive.Title>
                <HelpTooltip label="About Rename Subscription">
                  Leave empty to show the account email instead.
                </HelpTooltip>
              </div>
            </div>
            <div className="space-y-3 px-4 py-4">
              <Input
                aria-label="Subscription Name"
                value={label}
                maxLength={120}
                disabled={saving}
                onChange={(event) => setLabel(event.target.value)}
                placeholder={credential.safe_metadata.account_email ?? "Name"}
                autoFocus
              />
              {error ? (
                <div
                  role="alert"
                  className="rounded-md border border-destructive/50 bg-destructive/10 p-3 text-xs text-destructive"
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

type UsageLimit = {
  key: string;
  label: string;
  utilization: number;
  resetsAt: string;
  // Why the provider refused, shown on hover of a limit that was reached.
  reason: string | null;
};

// Every limit the subscription runs against: each quota window, then each
// model at its own limit (always full), shortest window first.
function usageLimits(
  windows: SubscriptionUsageWindow[],
  heldReason: string | null,
  modelHolds: SubscriptionModelHold[],
): UsageLimit[] {
  return [
    ...windows.map((window) => ({
      key: `window-${window.model_family ?? "shared"}-${window.minutes}`,
      label: window.label,
      utilization: window.utilization,
      resetsAt: window.resets_at,
      reason: window.utilization >= 1
        ? window.model_family != null ? `${window.label} usage limit reached.` : heldReason
        : null,
    })),
    ...modelHolds.filter((hold) => !windows.some((window) =>
      window.model_family === "fable" && window.utilization >= 1 && hold.model.startsWith("anthropic/claude-fable-"),
    )).map((hold) => ({
      key: `model-${hold.model}`,
      label: hold.display_name,
      utilization: 1,
      resetsAt: hold.unavailable_until,
      reason: hold.reason,
    })),
  ];
}

// One row per limit: its name, a meter that turns red at the limit, how much
// is used, and when it resets.
function UsageLimits({ limits }: { limits: UsageLimit[] }) {
  if (limits.length === 0) return null;
  return (
    <dl className="mt-3 grid max-w-2xl grid-cols-[minmax(0,1fr)_5.5rem_7rem] items-center gap-x-4 gap-y-2 text-xs sm:grid-cols-[8rem_minmax(3rem,1fr)_6rem_8rem]">
      {limits.map((limit) => {
        const percent = Math.round(limit.utilization * 100);
        const reached = percent >= 100;
        return (
          <div key={limit.key} className="contents">
            <dt
              className="truncate text-faint"
              title={limit.reason ?? undefined}
            >
              {limit.label}
            </dt>
            {/* Phones keep the numbers and drop the bar. */}
            <dd className="hidden sm:block">
              <span
                role="meter"
                aria-label={`${limit.label} Usage`}
                aria-valuenow={percent}
                aria-valuemin={0}
                aria-valuemax={100}
                className="block h-1 w-full overflow-hidden rounded-full bg-muted"
              >
                <span
                  className={cn(
                    "block h-full rounded-full",
                    reached ? "bg-destructive" : "bg-brand",
                  )}
                  style={{ width: `${Math.max(percent, 1)}%` }}
                />
              </span>
            </dd>
            <dd
              className={cn(
                "whitespace-nowrap text-right tabular-nums",
                reached ? "text-destructive" : "text-foreground",
              )}
            >
              {reached ? "Limit Reached" : `${percent}%`}
            </dd>
            <dd className="whitespace-nowrap text-muted-foreground">
              Resets {formatResetTime(limit.resetsAt)}
            </dd>
          </div>
        );
      })}
    </dl>
  );
}

const WEEK_MINUTES = 7 * 24 * 60;

// The windows that have not reset, as the API names and shows them: a held
// plan's window is already full.
function activeWindows(usage: SubscriptionUsage | null | undefined): SubscriptionUsageWindow[] {
  const now = Date.now();
  return (usage?.windows ?? []).filter((window) => Date.parse(window.resets_at) > now);
}

// Today's resets show the time, this week's the weekday, later ones the date:
// a weekday alone does not say which week a monthly window resets in.
function formatResetTime(value: string): string {
  const date = new Date(value);
  if (date.toDateString() === new Date().toDateString()) {
    return date.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  }
  return date.getTime() - Date.now() < WEEK_MINUTES * 60_000
    ? date.toLocaleDateString(undefined, { weekday: "short", hour: "numeric" })
    : date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function activeUnavailableUntil(
  credential: OrganizationCredential,
): string | null {
  const until = credential.unavailable_until;
  if (!until) return null;
  return Date.parse(until) > Date.now() ? until : null;
}

function activeModelHolds(
  holds: SubscriptionModelHold[] | undefined,
): SubscriptionModelHold[] {
  const now = Date.now();
  return (holds ?? []).filter(
    (hold) => Date.parse(hold.unavailable_until) > now,
  );
}
