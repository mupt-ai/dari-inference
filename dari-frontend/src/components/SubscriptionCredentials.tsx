import { useState, type FormEvent } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import {
  CircleCheck,
  Loader2,
  MoreHorizontal,
  Pencil,
  Plus,
  RefreshCw,
  Unplug,
  X,
} from "lucide-react";
import { Link } from "react-router-dom";

import {
  SUBSCRIPTION_PROVIDERS,
  SubscriptionConnectDialog,
  subscriptionProvider,
  type SubscriptionConnectTarget,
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
import {
  markCredentialAvailable,
  renameSubscription,
  setSubscriptionAutoReset,
  type OrganizationCredential,
} from "@/lib/auth";
import { cn, errorMessage, formatDateTime } from "@/lib/utils";

type SubscriptionCredentialsProps = {
  organizationId: string;
  credentials: OrganizationCredential[];
  // The organization is not on the Pro plan and has no admin override, so
  // connected subscriptions are saved but not used for routing.
  planRequired?: boolean;
  onDismissPlanNotice?: () => void;
  disabled?: boolean;
  onSaved: (credential: OrganizationCredential) => void;
  onRequestRemove: (credential: OrganizationCredential) => void;
  onInfo: (message: string) => void;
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
  planRequired = false,
  onDismissPlanNotice,
  disabled = false,
  onSaved,
  onRequestRemove,
  onInfo,
}: SubscriptionCredentialsProps) {
  const [connecting, setConnecting] =
    useState<SubscriptionConnectTarget | null>(null);
  const [renaming, setRenaming] = useState<OrganizationCredential | null>(null);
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
  }));

  return (
    <div className="space-y-3">
      <div>
        <h2 className="text-sm font-medium">Personal Subscriptions</h2>
        <p className="mt-1 text-xs text-muted-foreground">
          Your Codex and Claude Code plans. Dari uses one at a time and switches
          to the next when it hits a usage limit.
        </p>
      </div>

      {planRequired ? (
        <div
          role="status"
          className="flex items-center justify-between gap-3 border border-brand/60 bg-brand/10 p-3 text-[11px] text-foreground"
        >
          <p>
            Requires the Pro plan. Connected subscriptions stay saved, but
            requests use the router&apos;s provider keys until this organization{" "}
            <Link
              to="/usage"
              className="text-brand underline underline-offset-4"
            >
              starts Pro
            </Link>
            .
          </p>
          {onDismissPlanNotice ? (
            <Button
              type="button"
              variant="ghost"
              size="icon"
              className="-my-1.5 size-7 shrink-0"
              onClick={onDismissPlanNotice}
              aria-label="Dismiss Pro Plan Notice"
            >
              <X className="size-3.5" aria-hidden="true" />
            </Button>
          ) : null}
        </div>
      ) : null}

      <div className="space-y-3">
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
              <div className="flex min-w-0 items-baseline gap-2">
                <h3 className="text-sm font-medium text-foreground">
                  {config.title}
                </h3>
                {subscriptions.length === 0 ? (
                  <span className="text-xs text-muted-foreground">
                    Not Connected
                  </span>
                ) : null}
              </div>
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
            <ul className="divide-y divide-border">
              {subscriptions.map((credential, index) => (
                <SubscriptionRow
                  key={credential.id}
                  organizationId={organizationId}
                  credential={credential}
                  displayName={subscriptionTitle(credential, index)}
                  rotating={subscriptions.length > 1}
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
            </ul>
          </section>
        ))}
      </div>

      {connecting ? (
        <SubscriptionConnectDialog
          organizationId={organizationId}
          target={connecting}
          onClose={() => setConnecting(null)}
          onSaved={onSaved}
          onInfo={onInfo}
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
  rotating: boolean;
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
  rotating,
  disabled,
  onSaved,
  onInfo,
  onRename,
  onReconnect,
  onRequestRemove,
}: SubscriptionRowProps) {
  const [saving, setSaving] = useState(false);
  const heldUntil = activeUnavailableUntil(credential);
  const standby = rotating && !credential.subscription_active;
  const accountEmail = credential.safe_metadata.account_email;
  const details = [
    accountEmail && accountEmail !== displayName ? accountEmail : null,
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

  return (
    <li className="flex flex-wrap items-center gap-x-4 gap-y-2 px-3 py-3 transition-colors hover:bg-muted/30">
      <div className="min-w-0 flex-1 basis-48">
        <div className="flex flex-wrap items-center gap-2">
          <span className="truncate text-sm font-medium text-foreground">
            {displayName}
          </span>
          {credential.auto_redeem_resets ? (
            <span className="text-[11px] text-muted-foreground">
              Banked Resets On
            </span>
          ) : null}
        </div>
        <p className="mt-1 truncate text-[11px] text-muted-foreground">
          {details.join(" · ")}
        </p>
      </div>

      <div className="ml-auto flex items-center gap-2">
        <div className="text-right">
          <span
            className={cn(
              "inline-flex items-center gap-1.5 text-xs",
              heldUntil
                ? "text-destructive"
                : standby
                  ? "text-muted-foreground"
                  : "text-brand",
            )}
            title={
              heldUntil
                ? (credential.unavailable_reason ?? undefined)
                : undefined
            }
          >
            <span
              aria-hidden="true"
              className={cn(
                "size-1.5 shrink-0",
                heldUntil
                  ? "bg-destructive"
                  : standby
                    ? "border border-muted-foreground/60"
                    : "bg-brand",
              )}
            />
            {heldUntil ? "Limit Reached" : standby ? "Standby" : "Active"}
          </span>
          {heldUntil ? (
            <p className="mt-1 text-[11px] text-muted-foreground">
              Resets {formatDateTime(heldUntil)}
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
            <DropdownMenuItem onSelect={() => onReconnect(displayName)}>
              <RefreshCw className="size-3.5" aria-hidden="true" />
              Reconnect
            </DropdownMenuItem>
            {heldUntil ? (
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
            {credential.oauth_provider === "openai_codex" ? (
              <DropdownMenuCheckboxItem
                checked={credential.auto_redeem_resets}
                title="When every Codex subscription is exhausted, spend one of this account's banked resets instead of waiting."
                onCheckedChange={(enabled) =>
                  update(
                    () =>
                      setSubscriptionAutoReset(
                        organizationId,
                        credential.name,
                        enabled,
                      ),
                    enabled
                      ? `${displayName} will use banked resets when every Codex subscription is exhausted.`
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
    </li>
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
          className={cn(
            DIALOG_CONTENT_CLASS,
            "max-w-sm border border-border p-0 shadow-none",
          )}
        >
          <form onSubmit={save}>
            <div className="border-b border-border px-4 py-3">
              <DialogPrimitive.Title className="text-sm font-medium">
                Rename Subscription
              </DialogPrimitive.Title>
              <DialogPrimitive.Description className="mt-1 text-xs text-muted-foreground">
                Leave empty to show the account email instead.
              </DialogPrimitive.Description>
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
                  className="border border-destructive/50 bg-destructive/10 p-3 text-xs text-destructive"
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

function activeUnavailableUntil(
  credential: OrganizationCredential,
): string | null {
  const until = credential.unavailable_until;
  if (!until) return null;
  return Date.parse(until) > Date.now() ? until : null;
}
