import { X } from "lucide-react";
import { Link } from "react-router-dom";

import {
  SubscriptionCredentialCard,
  type SubscriptionProviderConfig,
} from "@/components/SubscriptionCredentialCard";
import { Button } from "@/components/ui/button";
import type {
  OrganizationCredential,
  SubscriptionOAuthProvider,
} from "@/lib/auth";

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

const PROVIDERS: Record<SubscriptionOAuthProvider, SubscriptionProviderConfig> =
  {
    openai_codex: {
      provider: "openai_codex",
      title: "OpenAI Subscription",
      description:
        "Used for OpenAI requests attributed to you, in any organization.",
      approvalLabel: "Continue To OpenAI",
      connectedMessage: "Connected OpenAI Subscription.",
    },
    anthropic_claude_code: {
      provider: "anthropic_claude_code",
      title: "Claude Code Subscription",
      description:
        "Used only when an attributed request comes from the Claude Code harness.",
      approvalLabel: "Continue To Anthropic",
      connectedMessage: "Connected Claude Code Subscription.",
    },
  };

export function subscriptionTitle(credential: OrganizationCredential): string {
  const title = credential.oauth_provider
    ? PROVIDERS[credential.oauth_provider].title
    : "Subscription";
  return credential.label ? `${title} (${credential.label})` : title;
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
  return (
    <div className="space-y-3">
      {planRequired ? (
        <div
          role="status"
          className="flex items-center justify-between gap-3 border border-brand/60 bg-brand/10 p-3 text-[11px] text-foreground"
        >
          <p>
            Requires the Pro plan. Connected subscriptions stay saved, but
            requests use the router&apos;s provider keys until this
            organization{" "}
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
      <div className="overflow-x-auto border border-border bg-card">
        <table className="w-full min-w-[720px] table-fixed">
          <thead>
            <tr className="border-b border-border text-left text-[11px] uppercase tracking-widest text-muted-foreground">
              <th className="w-[45%] px-3 py-2 font-normal">Subscription</th>
              <th className="w-[18%] px-3 py-2 font-normal">Status</th>
              <th className="w-[14%] px-3 py-2 font-normal">Last Used</th>
              <th className="w-[15%] px-3 py-2 font-normal">Updated</th>
              {/* Fits four icon actions: Mark Available, Reconnect, Connect Another, Disconnect. */}
              <th className="w-40 px-3 py-2 font-normal">
                <span className="sr-only">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {Object.values(PROVIDERS).flatMap((config) => {
              const connected = credentials
                .filter(
                  (credential) =>
                    credential.credential_scope === "user" &&
                    credential.oauth_provider === config.provider,
                )
                .sort((left, right) =>
                  left.created_at.localeCompare(right.created_at),
                );
              const rows = connected.length ? connected : [undefined];
              return rows.map((credential, index) => (
                <SubscriptionCredentialCard
                  key={`${organizationId}:${config.provider}:${credential?.id ?? "new"}`}
                  organizationId={organizationId}
                  config={config}
                  credential={credential}
                  rotating={connected.length > 1}
                  canConnectAnother={index === rows.length - 1}
                  disabled={disabled}
                  onSaved={onSaved}
                  onRequestRemove={onRequestRemove}
                  onInfo={onInfo}
                />
              ));
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
