import { useState } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { useSearchParams } from "react-router-dom";
import { CreditCard, ExternalLink, Plus } from "lucide-react";

import { HelpTooltip } from "@/components/EvalFormSections";
import {
  SUBSCRIPTION_PROVIDERS,
  SubscriptionConnectDialog,
  type SubscriptionProviderConfig,
} from "@/components/SubscriptionConnectDialog";
import { Button } from "@/components/ui/button";
import {
  DIALOG_CONTENT_CLASS,
  DIALOG_OVERLAY_CLASS,
} from "@/components/ui/dialog-classes";
import { SubscriptionLogo } from "@/components/SubscriptionLogo";
import { type SubscriptionOAuthProvider } from "@/lib/auth";
import {
  accountPlans,
  windowLabel,
  type AccountPlan,
  type LinkDevice,
  type LinkPlan,
} from "@/lib/linkPlans";
import { cn, formatDateTime } from "@/lib/utils";

type SubscriptionCredentialsProps = {
  // The user's plans, on whichever of their computers holds each.
  plans: LinkPlan[];
  disabled?: boolean;
};

export function SubscriptionCredentials({
  plans,
  disabled = false,
}: SubscriptionCredentialsProps) {
  const [connecting, setConnecting] =
    useState<SubscriptionOAuthProvider | null>(null);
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
        // A `?buy=` link opened this tab; it stays open without it.
        params.set("tab", "personal");
        return params;
      },
      { replace: true },
    );
  }
  const accounts = accountPlans(plans);
  const groups = SUBSCRIPTION_PROVIDERS.map((config) => ({
    config,
    subscriptions: accounts.filter((plan) => plan.kind === config.provider),
  }));

  return (
    <div className="space-y-4">
      <h2 className="inline-flex items-center gap-1.5 text-base font-medium">
        Personal Subscriptions
        <HelpTooltip label="About personal subscriptions">
          Plans connect on your computer with the Dari CLI or Dari for Mac,
          where your sign-in stays; Dari holds none. Each serves only while
          its computer is online. They belong to you, not to an organization.
        </HelpTooltip>
      </h2>

      <div className="space-y-2">
        {groups.map(({ config, subscriptions }) => (
          <section
            key={config.provider}
            aria-label={`${config.title} Subscriptions`}
            className="border border-border bg-card"
          >
            <div
              className={cn(
                "flex items-center justify-between gap-3 px-3 py-2",
                subscriptions.length > 0 && "border-b border-border",
              )}
            >
              <div className="flex min-w-0 items-center gap-2">
                <SubscriptionLogo
                  provider={config.provider}
                  className="text-muted-foreground"
                />
                <h3 className="text-sm text-foreground">{config.title}</h3>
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
                  onClick={() => setConnecting(config.provider)}
                  aria-label={`Add ${config.title} Subscription`}
                  className="h-6 px-2 text-xs"
                >
                  <Plus className="mr-1 size-3" aria-hidden="true" />
                  Add
                </Button>
              </div>
            </div>
            <ul className="divide-y divide-border">
              {subscriptions.map((plan) => (
                <SubscriptionRow key={plan.id} plan={plan} />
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
            setConnecting(buying.provider);
          }}
        />
      ) : null}
      {connecting ? (
        <SubscriptionConnectDialog
          provider={connecting}
          onClose={() => setConnecting(null)}
        />
      ) : null}
    </div>
  );
}

// A computer and whether it is online to serve.
export function DeviceChip({ device }: { device: LinkDevice }) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-sm border border-border px-1.5 py-px text-xs",
        device.online ? "text-foreground" : "text-muted-foreground",
      )}
    >
      <span
        aria-hidden="true"
        className={cn(
          "size-1.5 rounded-full",
          device.online ? "bg-brand" : "bg-muted-foreground/50",
        )}
      />
      {device.name}
      <span className="sr-only">{device.online ? "Online" : "Offline"}</span>
    </span>
  );
}

// One account's plan: the computers that hold it, and each quota window it
// last reported.
function SubscriptionRow({ plan }: { plan: AccountPlan }) {
  const now = Date.now();
  const windows = plan.usage.filter(
    (window) => Date.parse(window.resets_at) > now,
  );
  const held =
    plan.unavailable_until !== null && Date.parse(plan.unavailable_until) > now;
  return (
    <li className="flex flex-wrap items-center gap-x-6 gap-y-2 px-3 py-3">
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="truncate text-sm font-medium text-foreground">
            {plan.name}
          </span>
          {held ? (
            <span className="rounded-sm border border-warning/50 px-1.5 py-px text-xs text-warning">
              Limit Reached
            </span>
          ) : null}
        </div>
        <div className="mt-1.5 flex flex-wrap gap-1.5">
          {plan.devices.map((device) => (
            <DeviceChip key={device.id} device={device} />
          ))}
        </div>
      </div>
      {windows.length === 0 ? (
        <span className="text-xs text-muted-foreground">
          {held
            ? `Resets ${formatDateTime(plan.unavailable_until!)}`
            : "Usage Not Reported"}
        </span>
      ) : (
        <ul className="w-96 shrink-0 space-y-2">
          {windows.map((window) => {
            const percent = Math.min(100, Math.round(window.utilization * 100));
            const label = windowLabel(window);
            return (
              <li key={label}>
                <div className="flex justify-between gap-3 text-xs tabular-nums">
                  <span className="text-foreground">
                    {label} · {percent}% Used
                  </span>
                  <span className="text-muted-foreground">
                    Resets {formatDateTime(window.resets_at)}
                  </span>
                </div>
                <span
                  role="meter"
                  aria-label={`${plan.name} ${label} Usage`}
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={percent}
                  className="mt-1.5 block h-1 w-full overflow-hidden rounded-full bg-muted"
                >
                  <span
                    className={cn(
                      "block h-full rounded-full",
                      percent >= 100 ? "bg-warning" : "bg-brand",
                    )}
                    style={{ width: `${percent}%` }}
                  />
                </span>
              </li>
            );
          })}
        </ul>
      )}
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
