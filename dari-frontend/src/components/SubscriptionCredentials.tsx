import {
  SubscriptionCredentialCard,
  type SubscriptionProviderConfig,
} from "@/components/SubscriptionCredentialCard";
import type {
  OrganizationCredential,
  SubscriptionOAuthProvider,
} from "@/lib/auth";

type SubscriptionCredentialsProps = {
  organizationId: string;
  credentials: OrganizationCredential[];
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
      approvalLabel: "Open OpenAI",
      connectedMessage: "Connected OpenAI Subscription.",
      callbackUrl: "http://localhost:1455/auth/callback",
    },
    anthropic_claude_code: {
      provider: "anthropic_claude_code",
      title: "Claude Code Subscription",
      description:
        "Used only when an attributed request comes from the Claude Code harness.",
      approvalLabel: "Open Anthropic",
      connectedMessage: "Connected Claude Code Subscription.",
      callbackUrl: "http://localhost:53692/callback",
    },
  };

export function SubscriptionCredentials({
  organizationId,
  credentials,
  disabled = false,
  onSaved,
  onRequestRemove,
  onInfo,
}: SubscriptionCredentialsProps) {
  return (
    <section className="space-y-3">
      {Object.values(PROVIDERS).map((config) => (
        <SubscriptionCredentialCard
          key={`${organizationId}:${config.provider}`}
          organizationId={organizationId}
          config={config}
          credential={credentials.find(
            (credential) =>
              credential.credential_scope === "user" &&
              credential.oauth_provider === config.provider,
          )}
          disabled={disabled}
          onSaved={onSaved}
          onRequestRemove={onRequestRemove}
          onInfo={onInfo}
        />
      ))}
    </section>
  );
}
