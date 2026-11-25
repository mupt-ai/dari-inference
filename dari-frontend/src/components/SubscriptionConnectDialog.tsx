import { Fragment, useEffect, useRef, useState, type FormEvent } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { Check, Copy, ExternalLink, Loader2, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  DIALOG_CONTENT_CLASS,
  DIALOG_OVERLAY_CLASS,
} from "@/components/ui/dialog-classes";
import { Input } from "@/components/ui/input";
import { OnboardingPicker } from "@/components/onboarding/OnboardingPicker";
import { SubscriptionLogo } from "@/components/SubscriptionLogo";
import {
  completeSubscriptionOAuth,
  listCredentials,
  renameSubscription,
  startSubscriptionOAuth,
  type OrganizationCredential,
  type SubscriptionOAuthProvider,
  type SubscriptionOAuthStart,
} from "@/lib/auth";
import { cn, copyTextToClipboard, errorMessage } from "@/lib/utils";

export type SubscriptionProviderConfig = {
  provider: SubscriptionOAuthProvider;
  title: string;
  // Its name in `dari accounts subscription connect <name>`.
  cliName: string;
  vendor: string;
  instructions: string;
  // The vendor's plan page, where another account can subscribe.
  buyUrl?: string;
  // Where the signed-in account changes or cancels its plan.
  billingUrl?: string;
  // Set when the plan connects with a pasted key instead of a sign-in.
  pastedKey?: { label: string; placeholder: string };
};

export const SUBSCRIPTION_PROVIDERS: SubscriptionProviderConfig[] = [
  {
    provider: "openai_codex",
    cliName: "codex",
    title: "Codex",
    vendor: "OpenAI",
    instructions:
      "Continue to OpenAI, enter the one-time code, then return here.",
    buyUrl: "https://chatgpt.com/#pricing",
    billingUrl: "https://chatgpt.com/#settings/Account",
  },
  {
    provider: "anthropic_claude_code",
    cliName: "claude-code",
    title: "Claude Code",
    vendor: "Anthropic",
    instructions:
      "Continue to Anthropic, then paste the authorization code here.",
    buyUrl: "https://claude.ai/upgrade",
    billingUrl: "https://claude.ai/settings/billing",
  },
  {
    provider: "github_copilot",
    cliName: "github-copilot",
    title: "GitHub Copilot",
    vendor: "GitHub",
    instructions:
      "Continue to GitHub, enter the one-time code with the account that holds your Copilot plan, then return here.",
    buyUrl: "https://github.com/features/copilot/plans",
    billingUrl: "https://github.com/settings/copilot",
  },
  {
    provider: "xai_grok",
    cliName: "grok",
    title: "Grok",
    vendor: "xAI",
    instructions:
      "Continue to xAI, approve the one-time code with the account that holds your SuperGrok plan, then return here.",
    buyUrl: "https://grok.com/plans",
    billingUrl: "https://grok.com/plans",
  },
  {
    provider: "meta_muse",
    cliName: "muse-code",
    title: "Muse Code",
    vendor: "Meta",
    instructions:
      "Continue to Meta, approve the one-time code with the account that holds your Muse Code subscription, then return here.",
    buyUrl: "https://accountscenter.meta.com/muse_code/",
    billingUrl: "https://accountscenter.meta.com/muse_code/",
  },
  {
    provider: "opencode_go",
    cliName: "opencode-go",
    title: "OpenCode Go",
    vendor: "OpenCode",
    instructions:
      "Continue to OpenCode, approve the one-time code in the workspace that holds your Go subscription, then return here.",
    buyUrl: "https://opencode.ai/go",
    billingUrl: "https://opencode.ai/console",
  },
  {
    provider: "vercel_token_pass",
    cliName: "vercel-token-pass",
    title: "Vercel Token Pass",
    vendor: "Vercel",
    instructions:
      "Create a Token Pass key with vercel token-pass, or an AI Gateway key restricted to Token Pass only, then paste it here.",
    buyUrl: "https://vercel.com/get/token-pass",
    billingUrl:
      "https://vercel.com/d?to=%2F%5Bteam%5D%2F%7E%2Fai-gateway%2Ftoken-pass",
    pastedKey: { label: "Token Pass Key", placeholder: "Paste key" },
  },
];

export function subscriptionProvider(
  provider: SubscriptionOAuthProvider,
): SubscriptionProviderConfig {
  return SUBSCRIPTION_PROVIDERS.find((config) => config.provider === provider)!;
}

// Where a plan's token lives: on Dari, on the user's computer (its gateway
// syncs usage and Activity here), or privately on their computer.
export type SubscriptionPlace = "dari" | "computer" | "private";

const SUBSCRIPTION_PLACES: { value: SubscriptionPlace; label: string }[] = [
  { value: "dari", label: "On Dari" },
  { value: "computer", label: "On This Computer" },
  { value: "private", label: "Private" },
];

// Claude Code and Muse Code plans stay on the user's computer by default.
export function defaultSubscriptionPlace(
  provider: SubscriptionOAuthProvider,
): SubscriptionPlace {
  return provider === "anthropic_claude_code" || provider === "meta_muse"
    ? "computer"
    : "dari";
}

// How often the dialog looks for a plan connected on the user's computer.
const LOCAL_PLAN_POLL_MS = 3000;

// Adding connects a new subscription; reconnecting signs one in again.
export type SubscriptionConnectTarget =
  | { mode: "add"; provider: SubscriptionOAuthProvider }
  | {
      mode: "reconnect";
      credential: OrganizationCredential;
      displayName: string;
    };

type SubscriptionConnectDialogProps = {
  organizationId: string;
  target: SubscriptionConnectTarget;
  onClose: () => void;
  onSaved: (credential: OrganizationCredential) => void;
  onInfo: (message: string) => void;
  // A plan connected on the user's computer appeared.
  onLocalConnected?: () => void;
};

// A subscription's sign-in: open the provider, then finish with the code it
// shows.
export function useSubscriptionOAuth(
  organizationId: string,
  provider: SubscriptionOAuthProvider,
  credentialName?: string,
) {
  const [flow, setFlow] = useState<SubscriptionOAuthStart | null>(null);
  const [response, setResponse] = useState("");
  const [starting, setStarting] = useState(false);
  const [completing, setCompleting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function start(providerWindow: Window | null = null) {
    setStarting(true);
    setError(null);
    setResponse("");
    try {
      const started = await startSubscriptionOAuth(
        organizationId,
        provider,
        credentialName,
      );
      setFlow(started);
      if (providerWindow) providerWindow.location.href = started.authorization_url;
    } catch (startError) {
      providerWindow?.close();
      setError(errorMessage(startError));
    } finally {
      setStarting(false);
    }
  }

  async function open() {
    const providerWindow = window.open("about:blank", "_blank");
    if (!providerWindow) {
      setError("Please allow pop-ups for Dari, then try again.");
      return;
    }
    await start(providerWindow);
  }

  // The saved connection, or null when finishing failed and says why. On
  // success it stays busy: the caller moves on.
  async function complete(): Promise<OrganizationCredential | null> {
    const pasted = response.trim();
    if (!flow || (!flow.user_code && !pasted)) return null;
    setCompleting(true);
    setError(null);
    try {
      return await completeSubscriptionOAuth(
        organizationId,
        flow.session_token,
        pasted,
      );
    } catch (completionError) {
      setError(errorMessage(completionError));
      setCompleting(false);
      return null;
    }
  }

  // A pasted-key plan has nothing to open: start the session and finish it
  // with the key.
  async function connectKey(key: string): Promise<OrganizationCredential | null> {
    setCompleting(true);
    setError(null);
    try {
      const started = await startSubscriptionOAuth(
        organizationId,
        provider,
        credentialName,
      );
      return await completeSubscriptionOAuth(
        organizationId,
        started.session_token,
        key.trim(),
      );
    } catch (connectError) {
      setError(errorMessage(connectError));
      setCompleting(false);
      return null;
    }
  }

  return {
    flow,
    response,
    setResponse,
    starting,
    completing,
    busy: starting || completing,
    error,
    open,
    complete,
    connectKey,
  };
}

export function SubscriptionConnectDialog({
  organizationId,
  target,
  onClose,
  onSaved,
  onInfo,
  onLocalConnected,
}: SubscriptionConnectDialogProps) {
  const reconnecting = target.mode === "reconnect" ? target.credential : null;
  const provider =
    reconnecting?.oauth_provider ??
    (target.mode === "add" ? target.provider : "openai_codex");
  const [name, setName] = useState("");
  // A reconnect signs the plan in again where it is: on Dari.
  const [place, setPlace] = useState<SubscriptionPlace>(
    reconnecting ? "dari" : defaultSubscriptionPlace(provider),
  );
  const oauth = useSubscriptionOAuth(organizationId, provider, reconnecting?.name);
  const config = subscriptionProvider(provider);
  const { flow: activeFlow, starting, completing, busy, error } = oauth;

  // While the user connects on their computer, its gateway reports the plan
  // here; the dialog closes once a new one appears. The callbacks are read
  // when it does, so a parent's re-render does not start the watch over.
  const appeared = useRef({ onLocalConnected, onInfo, onClose });
  useEffect(() => {
    appeared.current = { onLocalConnected, onInfo, onClose };
  });
  useEffect(() => {
    if (place !== "computer") return;
    // The plans there when the watch began; until the first answer, any
    // plan connected since then is new.
    const since = Date.now();
    let known: Set<string> | null = null;
    let cancelled = false;
    async function look() {
      try {
        const { local_subscriptions } = await listCredentials(organizationId);
        if (cancelled) return;
        const plans = local_subscriptions.filter((plan) => plan.provider === provider);
        const added = plans.find((plan) => known === null
          ? Date.parse(plan.connected_at) >= since
          : !known.has(plan.id));
        known ??= new Set(plans.map((plan) => plan.id));
        if (added) {
          const { onLocalConnected, onInfo, onClose } = appeared.current;
          onLocalConnected?.();
          onInfo(`Connected ${config.title} on ${added.gateway_name}.`);
          onClose();
        }
      } catch {
        // The next look tries again.
      }
    }
    void look();
    const timer = window.setInterval(() => void look(), LOCAL_PLAN_POLL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [place, organizationId, provider, config.title]);

  async function finishAuthorization(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    let saved = config.pastedKey
      ? await oauth.connectKey(oauth.response)
      : await oauth.complete();
    if (!saved) return;
    // The connection is saved; a failed rename must not offer to connect again.
    const label = name.trim();
    let message =
      target.mode === "reconnect"
        ? `Reconnected ${target.displayName}.`
        : `Connected ${label || `${config.title} Subscription`}.`;
    if (label) {
      try {
        saved = await renameSubscription(organizationId, saved.name, label);
      } catch (renameError) {
        message = `Connected, but could not name it: ${errorMessage(renameError)}`;
      }
    }
    onSaved(saved);
    onInfo(message);
    onClose();
  }

  return (
    <DialogPrimitive.Root
      open
      onOpenChange={(open) => {
        if (!open && !busy) onClose();
      }}
    >
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className={DIALOG_OVERLAY_CLASS} />
        <DialogPrimitive.Content
          className={cn(
            DIALOG_CONTENT_CLASS,
            "max-h-[calc(100vh-2rem)] max-w-md overflow-y-auto p-0",
          )}
        >
          <div className="flex items-center justify-between gap-4 border-b border-border px-4 py-3">
            <div className="flex min-w-0 items-center gap-2">
              <SubscriptionLogo provider={config.provider} />
              <DialogPrimitive.Title className="text-sm font-medium">
                {target.mode === "reconnect"
                  ? `Reconnect ${target.displayName}`
                  : `Add ${config.title} Subscription`}
              </DialogPrimitive.Title>
            </div>
            <DialogPrimitive.Close asChild>
              <button
                type="button"
                aria-label="Close Subscription Dialog"
                disabled={busy}
                className="inline-flex size-7 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                <X className="size-4" aria-hidden="true" />
              </button>
            </DialogPrimitive.Close>
          </div>

          {reconnecting || activeFlow ? null : (
            <div className="border-b border-border px-4 py-3">
              <OnboardingPicker
                ariaLabel="Where The Plan Lives"
                items={SUBSCRIPTION_PLACES}
                value={place}
                onChange={setPlace}
                className="flex w-full [&>button]:flex-1"
              />
            </div>
          )}

          {place !== "dari" ? (
            <LocalConnect
              command={`dari accounts subscription connect ${config.cliName} --on ${place}`}
              waiting={place === "computer"}
            />
          ) : config.pastedKey ? (
            <form onSubmit={finishAuthorization}>
              <fieldset className="space-y-4 px-4 py-4" disabled={completing}>
                {reconnecting ? null : (
                  <label
                    htmlFor="subscription-name"
                    className="block space-y-1.5"
                  >
                    <span className="text-xs text-faint">
                      Name{" "}
                      <span className="normal-case tracking-normal">
                        (optional)
                      </span>
                    </span>
                    <Input
                      id="subscription-name"
                      value={name}
                      maxLength={120}
                      onChange={(event) => setName(event.target.value)}
                      placeholder="e.g. Work"
                    />
                  </label>
                )}
                <p className="text-xs leading-5 text-muted-foreground">
                  {config.instructions}
                </p>
                <label
                  htmlFor="subscription-pasted-key"
                  className="block space-y-1.5"
                >
                  <span className="text-xs text-faint">
                    {config.pastedKey.label}
                  </span>
                  <Input
                    id="subscription-pasted-key"
                    type="password"
                    value={oauth.response}
                    onChange={(event) => oauth.setResponse(event.target.value)}
                    placeholder={config.pastedKey.placeholder}
                    autoCapitalize="off"
                    autoComplete="off"
                    spellCheck={false}
                    className="font-mono"
                    autoFocus
                  />
                </label>
                {error ? <ConnectionError message={error} /> : null}
              </fieldset>
              <div className="flex justify-end border-t border-border px-4 py-3">
                <Button
                  type="submit"
                  size="sm"
                  disabled={completing || !oauth.response.trim()}
                >
                  {completing ? (
                    <Loader2 className="mr-2 h-3.5 w-3.5 animate-spin" />
                  ) : null}
                  {completing ? "Connecting…" : "Connect Subscription"}
                </Button>
              </div>
            </form>
          ) : activeFlow ? (
            <form onSubmit={finishAuthorization}>
              <fieldset className="space-y-4 px-4 py-4" disabled={completing}>
                {activeFlow.user_code ? (
                  <div className="space-y-3">
                    <p className="text-xs text-faint">
                      One-Time Code
                    </p>
                    <p className="select-all rounded-md border border-border bg-foreground/[0.03] p-3 font-mono text-xl tracking-widest">
                      {activeFlow.user_code}
                    </p>
                    <a
                      href={activeFlow.authorization_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="text-xs text-brand underline"
                    >
                      Continue To {config.vendor}
                    </a>
                    <p className="text-xs text-muted-foreground">
                      The code expires in 15 minutes. Only enter it if you
                      started this connection.
                    </p>
                  </div>
                ) : (
                  <label
                    htmlFor="subscription-authorization-response"
                    className="block space-y-1.5"
                  >
                    <span className="text-xs text-faint">
                      Authorization Code
                    </span>
                    <Input
                      id="subscription-authorization-response"
                      value={oauth.response}
                      onChange={(event) => oauth.setResponse(event.target.value)}
                      placeholder="Paste code"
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
                    (!activeFlow.user_code && !oauth.response.trim())
                  }
                >
                  {completing ? (
                    <Loader2 className="mr-2 h-3.5 w-3.5 animate-spin" />
                  ) : null}
                  {completing ? "Connecting…" : "Connect Subscription"}
                </Button>
              </div>
            </form>
          ) : (
            <>
              <div className="space-y-4 px-4 py-4">
                {reconnecting ? null : (
                  <>
                    <label
                      htmlFor="subscription-name"
                      className="block space-y-1.5"
                    >
                      <span className="text-xs text-faint">
                        Name{" "}
                        <span className="normal-case tracking-normal">
                          (optional)
                        </span>
                      </span>
                      <Input
                        id="subscription-name"
                        value={name}
                        maxLength={120}
                        disabled={busy}
                        onChange={(event) => setName(event.target.value)}
                        placeholder="e.g. Work"
                      />
                    </label>
                  </>
                )}
                <p className="text-xs leading-5 text-muted-foreground">
                  {config.instructions}
                </p>
                {starting ? (
                  <div className="flex items-center gap-2 text-xs text-muted-foreground">
                    <Loader2 className="size-3.5 animate-spin" />
                    Opening authorization…
                  </div>
                ) : null}
                {error ? <ConnectionError message={error} /> : null}
              </div>
              <div className="flex justify-end border-t border-border px-4 py-3">
                <Button
                  type="button"
                  size="sm"
                  disabled={busy}
                  onClick={() => void oauth.open()}
                >
                  {error ? "Try Again" : `Continue To ${config.vendor}`}
                  <ExternalLink className="ml-2 size-3.5" aria-hidden="true" />
                </Button>
              </div>
            </>
          )}
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

// Connecting on the user's computer happens in the Dari CLI there, so the
// token never reaches Dari.
function LocalConnect({ command, waiting }: { command: string; waiting: boolean }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    if (!(await copyTextToClipboard(command))) return;
    setCopied(true);
    window.setTimeout(() => setCopied(false), 2000);
  }
  return (
    <div className="space-y-3 px-4 py-4">
      <p className="text-xs leading-5 text-muted-foreground">
        Run this on your computer:
      </p>
      <div className="flex items-center gap-2 rounded-md border border-border bg-foreground/[0.03] py-1.5 pl-3 pr-1.5">
        <code className="min-w-0 flex-1 font-mono text-xs leading-5">
          {/* Wraps between words only, so a flag never splits after its dashes. */}
          {command.split(" ").map((word, index) => (
            <Fragment key={index}>
              {index > 0 ? " " : null}
              <span className="whitespace-nowrap">{word}</span>
            </Fragment>
          ))}
        </code>
        <button
          type="button"
          aria-label="Copy Command"
          onClick={copy}
          className="inline-flex size-7 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          {copied ? (
            <Check className="size-3.5 text-brand" aria-hidden="true" />
          ) : (
            <Copy className="size-3.5" aria-hidden="true" />
          )}
        </button>
        <span role="status" className="sr-only">
          {copied ? "Command copied" : ""}
        </span>
      </div>
      {waiting ? (
        <p className="flex items-center gap-2 text-xs text-muted-foreground">
          <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
          This window updates when the plan appears.
        </p>
      ) : null}
    </div>
  );
}

function ConnectionError({ message }: { message: string }) {
  return (
    <div
      role="alert"
      className="rounded-md border border-destructive/50 bg-destructive/10 p-3 text-xs text-destructive"
    >
      {message}
    </div>
  );
}
