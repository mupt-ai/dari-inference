import { useState } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { useSearchParams } from "react-router-dom";
import {
  CreditCard,
  ExternalLink,
  MoreHorizontal,
  Plus,
  Unplug,
} from "lucide-react";

import { HelpTooltip } from "@/components/EvalFormSections";
import {
  SUBSCRIPTION_PROVIDERS,
  SubscriptionConnectDialog,
  localConnectCommand,
  subscriptionProvider,
  type SubscriptionProviderConfig,
} from "@/components/SubscriptionConnectDialog";
import { Button } from "@/components/ui/button";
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
import { SubscriptionLogo } from "@/components/SubscriptionLogo";
import {
  type OrganizationCredential,
  type SubscriptionOAuthProvider,
} from "@/lib/auth";
import { cn, formatDateTime } from "@/lib/utils";

type SubscriptionCredentialsProps = {
  credentials: OrganizationCredential[];
  disabled?: boolean;
  onRequestRemove: (credential: OrganizationCredential) => void;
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
  credentials,
  disabled = false,
  onRequestRemove,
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
        return params;
      },
      { replace: true },
    );
  }
  const groups = SUBSCRIPTION_PROVIDERS.map((config) => ({
    config,
    subscriptions: credentials
      .filter(
        (credential) =>
          credential.credential_scope === "user" &&
          credential.oauth_provider === config.provider,
      )
      .sort((left, right) => left.created_at.localeCompare(right.created_at)),
  }));

  return (
    <div className="space-y-4">
      <h2 className="inline-flex items-center gap-1.5 text-base font-medium">
        Personal Subscriptions
        <HelpTooltip label="About personal subscriptions">
          Plans connect on your computer with the Dari CLI, where your sign-in
          stays; Dari holds none. A plan Dari stored before is listed here until
          it is deleted.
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
              {subscriptions.map((credential, index) => (
                <SubscriptionRow
                  key={credential.id}
                  credential={credential}
                  displayName={subscriptionTitle(credential, index)}
                  disabled={disabled}
                  onRequestRemove={() => onRequestRemove(credential)}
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

// A plan Dari stored before it stopped holding plans: it serves nothing and
// awaits deletion, so it says where to connect it instead.
function SubscriptionRow({
  credential,
  displayName,
  disabled,
  onRequestRemove,
}: {
  credential: OrganizationCredential;
  displayName: string;
  disabled: boolean;
  onRequestRemove: () => void;
}) {
  const { account_email: accountEmail } = credential.safe_metadata;
  const config = credential.oauth_provider
    ? subscriptionProvider(credential.oauth_provider)
    : undefined;
  const billingUrl = config?.billingUrl;
  const details = [
    accountEmail && accountEmail !== displayName ? accountEmail : null,
    credential.last_used_at
      ? `Used ${formatDateTime(credential.last_used_at)}`
      : "Never Used",
  ].filter(Boolean);

  return (
    <li className="px-3 py-3 transition-colors hover:bg-muted/30">
      <div className="flex items-center gap-4">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="truncate text-sm font-medium text-foreground">
              {displayName}
            </span>
            <span className="rounded-sm border border-destructive/50 px-1.5 py-px text-xs text-destructive">
              Removed
            </span>
          </div>
          <p className="mt-1 truncate text-xs text-muted-foreground">
            {details.join(" · ")}
          </p>
          {config ? (
            <p className="mt-2 text-xs leading-5 text-muted-foreground">
              {config.vendor}'s terms don't allow Dari to store your sign-in, so
              this plan no longer serves requests and will be deleted. Connect
              it on your computer instead:{" "}
              <code className="font-mono text-foreground">
                {localConnectCommand(config)}
              </code>
            </p>
          ) : null}
        </div>

        {/* Non-modal so a dialog opened from an item keeps pointer events. */}
        <DropdownMenu modal={false}>
          <DropdownMenuTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              size="icon"
              disabled={disabled}
              className="size-7"
              aria-label={`Manage ${displayName}`}
            >
              <MoreHorizontal className="size-3.5" aria-hidden="true" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="min-w-48 text-xs">
            {billingUrl ? (
              <>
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
                <DropdownMenuSeparator />
              </>
            ) : null}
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
