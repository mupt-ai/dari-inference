import { Fragment, useState, type FormEvent } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import {
  CircleCheck,
  ExternalLink,
  Link2,
  Loader2,
  RefreshCw,
  Unplug,
  X,
} from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  DIALOG_CONTENT_CLASS,
  DIALOG_OVERLAY_CLASS,
} from "@/components/ui/dialog-classes";
import { Input } from "@/components/ui/input";
import {
  completeSubscriptionOAuth,
  markCredentialAvailable,
  startSubscriptionOAuth,
  type OrganizationCredential,
  type SubscriptionOAuthProvider,
  type SubscriptionOAuthStart,
} from "@/lib/auth";
import { cn, errorMessage, formatDateTime } from "@/lib/utils";

export type SubscriptionProviderConfig = {
  provider: SubscriptionOAuthProvider;
  title: string;
  description: string;
  approvalLabel: string;
  connectedMessage: string;
  callbackUrl?: string;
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
  const [dialogOpen, setDialogOpen] = useState(false);
  const [activeFlow, setActiveFlow] = useState<SubscriptionOAuthStart | null>(
    null,
  );
  const [authorizationResponse, setAuthorizationResponse] = useState("");
  const [starting, setStarting] = useState(false);
  const [completing, setCompleting] = useState(false);
  const [markingAvailable, setMarkingAvailable] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function beginConnection() {
    setDialogOpen(true);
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
    if (!activeFlow || (!activeFlow.user_code && !response)) return;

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
    setDialogOpen(false);
    setActiveFlow(null);
    setAuthorizationResponse("");
    setError(null);
  }

  async function markAvailable() {
    if (!credential) return;
    setMarkingAvailable(true);
    try {
      onSaved(await markCredentialAvailable(organizationId, credential.name));
      onInfo(`${config.title} marked available.`);
    } catch (markError) {
      onInfo(errorMessage(markError));
    } finally {
      setMarkingAvailable(false);
    }
  }

  const authorizing = dialogOpen;
  const busy = starting || completing || markingAvailable;
  const unavailableUntil = activeUnavailableUntil(credential);
  const statusLabel = authorizing
    ? "Awaiting Authorization"
    : unavailableUntil
      ? "Usage Limit Reached"
      : credential
        ? "Connected"
        : "Not Connected";
  const statusTextClass = authorizing || (credential && !unavailableUntil)
    ? "text-brand"
    : unavailableUntil
      ? "text-destructive"
      : "text-muted-foreground";
  const statusMarkerClass = authorizing
    ? "border border-brand"
    : unavailableUntil
      ? "bg-destructive"
      : credential
        ? "bg-brand"
        : "border border-muted-foreground/50";

  return (
    <Fragment>
      <tr className="transition-colors hover:bg-muted/30">
        <td className="px-3 py-2.5">
          <h3 className="text-xs font-medium text-foreground">{config.title}</h3>
          <p className="mt-0.5 truncate text-[11px] text-muted-foreground">
            {config.description}
          </p>
        </td>
        <td className="px-3 py-2.5">
          <span
            className={`flex items-center gap-1.5 text-[10px] uppercase tracking-widest ${statusTextClass}`}
          >
            <span
              aria-hidden="true"
              className={`h-1.5 w-1.5 shrink-0 ${statusMarkerClass}`}
            />
            {statusLabel}
          </span>
          {unavailableUntil ? (
            <p
              className="mt-0.5 text-[11px] text-muted-foreground"
              title={credential?.unavailable_reason ?? undefined}
            >
              Resets {formatDateTime(unavailableUntil)}
            </p>
          ) : null}
        </td>
        <td className="px-3 py-2.5 text-xs text-muted-foreground">
          {credential?.last_used_at
            ? formatDateTime(credential.last_used_at)
            : credential
              ? "Never"
              : "—"}
        </td>
        <td className="px-3 py-2.5 text-xs text-muted-foreground">
          {credential ? formatDateTime(credential.updated_at) : "—"}
        </td>
        <td className="px-3 py-2.5">
          <div className="flex items-center justify-end gap-1">
            {credential ? (
              <>
                {unavailableUntil ? (
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    disabled={disabled || busy}
                    onClick={markAvailable}
                    className="size-7"
                    aria-label={`Mark ${config.title} Available`}
                    title="Mark Available"
                  >
                    {markingAvailable ? (
                      <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
                    ) : (
                      <CircleCheck className="size-3.5" aria-hidden="true" />
                    )}
                  </Button>
                ) : null}
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  disabled={disabled || busy || authorizing}
                  onClick={beginConnection}
                  className="size-7"
                  aria-label={`Reconnect ${config.title}`}
                >
                  <RefreshCw className="size-3.5" aria-hidden="true" />
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  disabled={disabled || busy}
                  onClick={() => onRequestRemove(credential)}
                  className="size-7"
                  aria-label={`Disconnect ${config.title}`}
                >
                  <Unplug className="size-3.5" aria-hidden="true" />
                </Button>
              </>
            ) : !authorizing ? (
              <Button
                type="button"
                variant="ghost"
                size="icon"
                disabled={disabled || busy}
                onClick={beginConnection}
                className="size-7"
                aria-label={`Connect ${config.title}`}
              >
                <Link2 className="size-3.5" aria-hidden="true" />
              </Button>
            ) : null}
          </div>
        </td>
      </tr>

      <DialogPrimitive.Root
        open={authorizing}
        onOpenChange={(open) => {
          if (!open && !busy) cancelAuthorization();
        }}
      >
        <DialogPrimitive.Portal>
          <DialogPrimitive.Overlay className={DIALOG_OVERLAY_CLASS} />
          <DialogPrimitive.Content
            className={cn(
              DIALOG_CONTENT_CLASS,
              "max-h-[calc(100vh-2rem)] max-w-md overflow-y-auto border border-border p-0 shadow-none",
            )}
          >
            <div className="flex items-start justify-between gap-4 border-b border-border px-4 py-3">
              <div>
                <DialogPrimitive.Title className="text-sm font-medium">
                  {credential ? "Reconnect" : "Connect"} {config.title}
                </DialogPrimitive.Title>
                <DialogPrimitive.Description className="mt-1 text-xs text-muted-foreground">
                  {activeFlow
                    ? activeFlow.user_code
                      ? "Enter this code at OpenAI, approve access, then return here to connect."
                      : "Paste the full localhost URL from your browser's address bar. The error page is expected."
                    : starting
                      ? "Opening the authorization page…"
                      : error
                      ? "The authorization page could not be opened."
                      : "You’ll return here after authorizing."}
                </DialogPrimitive.Description>
              </div>
              <DialogPrimitive.Close asChild>
                <button
                  type="button"
                  aria-label={`Close ${config.title} Connection Dialog`}
                  disabled={busy}
                  className="inline-flex size-7 shrink-0 items-center justify-center text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                >
                  <X className="size-4" aria-hidden="true" />
                </button>
              </DialogPrimitive.Close>
            </div>

            {activeFlow ? (
              <form onSubmit={finishAuthorization}>
                <fieldset className="space-y-4 px-4 py-4" disabled={completing}>
                  {activeFlow.user_code ? (
                    <div className="space-y-3">
                      <p className="text-[11px] uppercase tracking-widest text-muted-foreground">
                        One-Time Code
                      </p>
                      <p className="select-all border border-border p-3 font-mono text-xl tracking-widest">
                        {activeFlow.user_code}
                      </p>
                      <a
                        href={activeFlow.authorization_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="text-xs text-brand underline"
                      >
                        Continue To OpenAI
                      </a>
                      <p className="text-xs text-muted-foreground">
                        The code expires in 15 minutes. Only enter it if you started this connection.
                      </p>
                    </div>
                  ) : (
                    <label
                      htmlFor={`subscription-authorization-response-${config.provider}`}
                      className="block space-y-1.5"
                    >
                      <span className="text-[11px] uppercase tracking-widest text-muted-foreground">
                        Localhost URL
                      </span>
                      <Input
                        id={`subscription-authorization-response-${config.provider}`}
                        value={authorizationResponse}
                        onChange={(event) =>
                          setAuthorizationResponse(event.target.value)
                        }
                        placeholder={config.callbackUrl}
                        autoCapitalize="off"
                        spellCheck={false}
                        className="font-mono"
                        autoFocus
                      />
                    </label>
                  )}
                  {error ? <ConnectionError message={error} /> : null}
                </fieldset>
                <div className="flex justify-end border-t border-border px-4 py-3">
                  <Button
                    type="submit"
                    size="sm"
                    disabled={
                      completing ||
                      (!activeFlow.user_code && !authorizationResponse.trim())
                    }
                  >
                    {completing ? (
                      <Loader2 className="mr-2 h-3.5 w-3.5 animate-spin" />
                    ) : null}
                    {completing ? "Connecting…" : "Connect Subscription"}
                  </Button>
                </div>
              </form>
            ) : starting || error ? (
              <>
                <div className="px-4 py-5">
                  {starting ? (
                    <div className="flex items-center gap-2 text-xs text-muted-foreground">
                      <Loader2 className="size-3.5 animate-spin" />
                      Opening authorization…
                    </div>
                  ) : null}
                  {error ? <ConnectionError message={error} /> : null}
                </div>
                {error ? (
                  <div className="flex justify-end border-t border-border px-4 py-3">
                    <Button type="button" size="sm" onClick={openProvider}>
                      Try Again
                    </Button>
                  </div>
                ) : null}
              </>
            ) : (
              <>
                <div className="px-4 py-4">
                  <p className="text-xs leading-5 text-muted-foreground">
                    {config.provider === "openai_codex"
                      ? "Get a one-time code to enter at OpenAI. Enable device code login in your ChatGPT security settings if needed, approve access, then return here to connect."
                      : "After approval, your browser will redirect to a localhost page that may fail to load. This is expected. Copy the full URL from the address bar, return here, and paste it to finish."}
                  </p>
                </div>
                <div className="flex justify-end border-t border-border px-4 py-3">
                  <Button type="button" size="sm" onClick={openProvider}>
                    {config.approvalLabel}
                    <ExternalLink className="ml-2 size-3.5" aria-hidden="true" />
                  </Button>
                </div>
              </>
            )}
          </DialogPrimitive.Content>
        </DialogPrimitive.Portal>
      </DialogPrimitive.Root>
    </Fragment>
  );
}

function ConnectionError({ message }: { message: string }) {
  return (
    <div
      role="alert"
      className="border border-destructive/50 bg-destructive/10 p-3 text-xs text-destructive"
    >
      {message}
    </div>
  );
}

function activeUnavailableUntil(
  credential: OrganizationCredential | undefined,
): string | null {
  const until = credential?.unavailable_until;
  if (!until) return null;
  return Date.parse(until) > Date.now() ? until : null;
}
