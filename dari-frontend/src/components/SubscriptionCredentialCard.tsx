import { useState, type FormEvent } from "react";
import { ExternalLink, Loader2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  completeSubscriptionOAuth,
  startSubscriptionOAuth,
  type OrganizationCredential,
  type SubscriptionOAuthProvider,
  type SubscriptionOAuthStart,
} from "@/lib/auth";
import { errorMessage, formatDateTime } from "@/lib/utils";

export type SubscriptionProviderConfig = {
  provider: SubscriptionOAuthProvider;
  title: string;
  description: string;
  approvalLabel: string;
  connectedMessage: string;
  callbackUrl: string;
};

type SubscriptionCredentialCardProps = {
  organizationId: string;
  config: SubscriptionProviderConfig;
  credential?: OrganizationCredential;
  disabled: boolean;
  onSaved: (credential: OrganizationCredential) => void;
  onRequestRemove: (credential: OrganizationCredential) => void;
  onInfo: (message: string) => void;
};

export function SubscriptionCredentialCard({
  organizationId,
  config,
  credential,
  disabled,
  onSaved,
  onRequestRemove,
  onInfo,
}: SubscriptionCredentialCardProps) {
  const [showConnectionIntro, setShowConnectionIntro] = useState(false);
  const [activeFlow, setActiveFlow] = useState<SubscriptionOAuthStart | null>(
    null,
  );
  const [authorizationResponse, setAuthorizationResponse] = useState("");
  const [starting, setStarting] = useState(false);
  const [completing, setCompleting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function beginConnection() {
    setShowConnectionIntro(true);
    setError(null);
  }

  async function openProvider() {
    const providerWindow = window.open("about:blank", "_blank");
    if (!providerWindow) {
      setError("Please allow pop-ups for Dari, then try again.");
      return;
    }

    setStarting(true);
    setError(null);
    setAuthorizationResponse("");
    try {
      const flow = await startSubscriptionOAuth(
        organizationId,
        config.provider,
      );
      setActiveFlow(flow);
      setShowConnectionIntro(false);
      providerWindow.location.href = flow.authorization_url;
    } catch (startError) {
      providerWindow.close();
      setError(errorMessage(startError));
    } finally {
      setStarting(false);
    }
  }

  async function finishAuthorization(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const response = authorizationResponse.trim();
    if (!activeFlow || !response) return;

    setCompleting(true);
    setError(null);
    try {
      const saved = await completeSubscriptionOAuth(
        organizationId,
        activeFlow.session_token,
        response,
      );
      onSaved(saved);
      onInfo(config.connectedMessage);
      cancelAuthorization();
    } catch (completionError) {
      setError(errorMessage(completionError));
    } finally {
      setCompleting(false);
    }
  }

  function cancelAuthorization() {
    setShowConnectionIntro(false);
    setActiveFlow(null);
    setAuthorizationResponse("");
    setError(null);
  }

  const authorizing = showConnectionIntro || activeFlow !== null;
  const busy = starting || completing;
  const statusLabel = authorizing
    ? "Awaiting Authorization"
    : credential
      ? "Connected"
      : "Not Connected";
  const statusTextClass =
    authorizing || credential ? "text-brand" : "text-muted-foreground";
  const statusMarkerClass = authorizing
    ? "border border-brand"
    : credential
      ? "bg-brand"
      : "border border-muted-foreground/50";

  return (
    <div className="border border-border bg-card">
      <div className="flex flex-col gap-3 px-4 py-3 md:flex-row md:items-start md:justify-between">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <h3 className="text-sm font-medium">{config.title}</h3>
            <span
              className={`flex items-center gap-1.5 text-[10px] uppercase tracking-widest ${statusTextClass}`}
            >
              <span
                aria-hidden="true"
                className={`h-1.5 w-1.5 shrink-0 ${statusMarkerClass}`}
              />
              {statusLabel}
            </span>
          </div>
          <p className="mt-1 text-xs text-muted-foreground">
            {config.description}
          </p>
        </div>
        {!credential && !authorizing ? (
          <Button
            type="button"
            size="sm"
            disabled={disabled || busy}
            onClick={beginConnection}
            className="shrink-0 self-start"
          >
            {starting ? (
              <Loader2 className="mr-2 h-3.5 w-3.5 animate-spin" />
            ) : null}
            {starting ? "Starting…" : "Connect"}
          </Button>
        ) : null}
      </div>

      {credential ? (
        <div className="flex flex-col gap-3 border-t border-border px-4 py-3 md:flex-row md:items-center md:justify-between">
          <div className="flex flex-wrap gap-x-6 gap-y-1 text-xs text-muted-foreground">
            <div>
              <span className="uppercase tracking-widest">Updated</span>{" "}
              <span className="text-foreground">
                {formatDateTime(credential.updated_at)}
              </span>
            </div>
            <div>
              <span className="uppercase tracking-widest">Last Used</span>{" "}
              <span className="text-foreground">
                {credential.last_used_at
                  ? formatDateTime(credential.last_used_at)
                  : "Never"}
              </span>
            </div>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={disabled || busy || authorizing}
              onClick={beginConnection}
            >
              {starting ? (
                <Loader2 className="mr-2 h-3.5 w-3.5 animate-spin" />
              ) : null}
              {starting ? "Starting…" : "Reconnect"}
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={disabled || busy}
              onClick={() => onRequestRemove(credential)}
              className="text-muted-foreground hover:bg-destructive/10 hover:text-destructive-foreground"
            >
              Disconnect
            </Button>
          </div>
        </div>
      ) : null}

      {showConnectionIntro ? (
        <div className="border-t border-border bg-background">
          <div className="flex items-start justify-between gap-3 px-4 py-4">
            <div className="max-w-2xl">
              <p className="text-sm font-medium">
                One More Step After Approval
              </p>
              <p className="mt-1 text-xs leading-5 text-muted-foreground">
                Copy the localhost URL from your address bar and paste it back
                here. A connection error there is expected.
              </p>
              <p className="mt-2 break-all font-mono text-[10px] text-muted-foreground">
                {config.callbackUrl}
              </p>
            </div>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={starting}
              onClick={cancelAuthorization}
              className="shrink-0 text-muted-foreground hover:text-foreground"
            >
              Cancel
            </Button>
          </div>
          <div className="flex justify-end border-t border-border bg-muted/20 px-4 py-3">
            <Button
              type="button"
              size="sm"
              disabled={starting}
              onClick={openProvider}
            >
              {starting ? (
                <Loader2 className="mr-2 h-3.5 w-3.5 animate-spin" />
              ) : null}
              {starting ? "Opening…" : "Continue To Provider"}
              {!starting ? <ExternalLink className="ml-2 h-3.5 w-3.5" /> : null}
            </Button>
          </div>
        </div>
      ) : null}

      {activeFlow ? (
        <div className="border-t border-border bg-background">
          <div className="flex items-start justify-between gap-3 px-4 py-4">
            <form onSubmit={finishAuthorization} className="min-w-0 flex-1">
              <label
                htmlFor={`subscription-authorization-response-${config.provider}`}
                className="block text-sm font-medium"
              >
                Paste The Localhost URL
              </label>
              <p className="mt-1 text-xs leading-5 text-muted-foreground">
                Copy the full URL from the localhost page&apos;s address bar and
                paste it below.
              </p>
              <div className="mt-3 flex flex-col gap-2 md:flex-row">
                <Input
                  id={`subscription-authorization-response-${config.provider}`}
                  value={authorizationResponse}
                  onChange={(event) =>
                    setAuthorizationResponse(event.target.value)
                  }
                  placeholder="Paste The Full Localhost URL"
                  autoCapitalize="off"
                  spellCheck={false}
                  disabled={completing}
                  className="font-mono"
                  autoFocus
                />
                <Button
                  type="submit"
                  disabled={completing || !authorizationResponse.trim()}
                  className="shrink-0"
                >
                  {completing ? (
                    <Loader2 className="mr-2 h-3.5 w-3.5 animate-spin" />
                  ) : null}
                  {completing ? "Connecting…" : "Finish Connecting"}
                </Button>
              </div>
            </form>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={completing}
              onClick={cancelAuthorization}
              className="shrink-0 text-muted-foreground hover:text-foreground"
            >
              Cancel
            </Button>
          </div>
        </div>
      ) : null}

      {error ? (
        <div
          role="alert"
          className="border-t border-destructive/50 bg-destructive/10 px-4 py-3 text-sm"
        >
          {error}
        </div>
      ) : null}
    </div>
  );
}
