import {
  useEffect,
  useRef,
  useState,
  type ComponentProps,
  type FormEvent,
  type ReactNode,
} from "react";
import {
  ArrowLeft,
  Check,
  ExternalLink,
  Loader2,
  Plus,
  ShieldCheck,
  Trash2,
  X,
  Zap,
} from "lucide-react";

import { HelpTooltip } from "@/components/EvalFormSections";
import { LinkLogo } from "@/components/LinkLogo";
import {
  DEVICE_POLL_MS,
  useSubscriptionOAuth,
} from "@/components/SubscriptionConnectDialog";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import type {
  OrganizationCredential,
  SubscriptionOAuthProvider,
  SubscriptionOAuthStart,
} from "@/lib/auth";
import {
  LINK_KINDS,
  linkPlanNotes,
  type LinkAuthorizeRequest,
  type LinkConsent,
  type LinkConsentPlan,
  type LinkKeyProvider,
} from "@/lib/link";
import { cn } from "@/lib/utils";

/* Dari Link's consent popup, one step at a time, like the self-hosted popup:
   one card with Back and Close in its corners, the step's content, and one
   full-width button at the bottom. In a popup the card is the window; in a
   wider tab it floats on the page. */

const ICON_BUTTON =
  "inline-flex size-8 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-50";

export function LinkFrame({
  children,
  footer,
  onBack,
  onClose,
  onSubmit,
  busy = false,
}: {
  children: ReactNode;
  footer?: ReactNode;
  onBack?: () => void;
  onClose?: () => void;
  // A step with a field submits on Enter.
  onSubmit?: () => void;
  busy?: boolean;
}) {
  const content = (
    <>
      <div className="flex flex-1 flex-col px-6 pb-4 pt-7">{children}</div>
      {footer ? <div className="flex-none px-6 pb-6 pt-2">{footer}</div> : null}
    </>
  );
  return (
    <div className="flex min-h-screen flex-col bg-card min-[560px]:items-center min-[560px]:justify-center min-[560px]:bg-background min-[560px]:p-6">
      <section className="relative flex min-w-0 flex-1 flex-col bg-card min-[560px]:min-h-[620px] min-[560px]:w-[400px] min-[560px]:flex-none min-[560px]:overflow-hidden min-[560px]:rounded-lg min-[560px]:border min-[560px]:border-border min-[560px]:shadow-2xl min-[560px]:shadow-black/50">
        <header className="flex h-[52px] flex-none items-center justify-center border-b border-border">
          <img src="/logo-mark.svg" alt="Dari" width={24} height={24} />
        </header>
        {onBack ? (
          <button
            type="button"
            aria-label="Back"
            disabled={busy}
            onClick={onBack}
            className={cn(ICON_BUTTON, "absolute left-3 top-2.5")}
          >
            <ArrowLeft className="size-4" aria-hidden="true" />
          </button>
        ) : null}
        {onClose ? (
          <button
            type="button"
            aria-label="Close"
            disabled={busy}
            onClick={onClose}
            className={cn(ICON_BUTTON, "absolute right-3 top-2.5")}
          >
            <X className="size-4" aria-hidden="true" />
          </button>
        ) : null}
        {onSubmit ? (
          <form
            className="flex flex-1 flex-col"
            onSubmit={(event: FormEvent<HTMLFormElement>) => {
              event.preventDefault();
              onSubmit();
            }}
          >
            {content}
          </form>
        ) : (
          content
        )}
      </section>
    </div>
  );
}

function Title({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <h1 className={cn("mb-5 text-xl font-medium leading-snug", className)}>
      {children}
    </h1>
  );
}

// The provider's mark in a small tile above a step's title.
function Who({ id, name }: { id: string; name: string }) {
  return (
    <span className="mb-4 inline-flex size-10 items-center justify-center self-start rounded-md border border-border bg-background">
      <LinkLogo id={id} name={name} className="size-5" />
    </span>
  );
}

function StepError({ message }: { message: string | null }) {
  if (!message) return null;
  return (
    <div
      role="alert"
      className="mt-4 rounded-md border border-destructive/50 bg-destructive/10 p-3 text-[13px]"
    >
      {message}
    </div>
  );
}

function PrimaryButton({
  children,
  busy = false,
  disabled,
  ...props
}: ComponentProps<typeof Button> & { busy?: boolean }) {
  return (
    <Button size="lg" className="w-full" disabled={busy || disabled} {...props}>
      {busy ? <Loader2 className="mr-2 size-4 animate-spin" aria-hidden="true" /> : null}
      {children}
    </Button>
  );
}

// A message in the card: an invalid request, a load failure, or loading.
export function LinkNotice({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <LinkFrame>
      <Title className="mb-2">{title}</Title>
      {children ? <p className="text-sm text-muted-foreground">{children}</p> : null}
    </LinkFrame>
  );
}

export function LinkLoading() {
  return (
    <LinkFrame>
      <div className="flex flex-1 items-center justify-center gap-2 text-sm text-muted-foreground">
        <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
        Loading…
      </div>
    </LinkFrame>
  );
}

// What connecting means, and one button.
export function LinkIntroStep({
  consent,
  onContinue,
  onClose,
}: {
  consent: LinkConsent;
  onContinue: () => void;
  onClose: () => void;
}) {
  const app = consent.app.name;
  const kinds = consent.connectable.map((kind) => LINK_KINDS[kind].name);
  const hasKeys = consent.key_providers.length > 0;
  if (kinds.length === 0 && !hasKeys) {
    return (
      <LinkFrame onClose={onClose}>
        <Title className="mb-2">Nothing To Connect</Title>
        <p className="text-sm text-muted-foreground">
          {app} asks for a kind of subscription Dari cannot connect here.
        </p>
      </LinkFrame>
    );
  }
  const names = [...kinds, ...(hasKeys ? ["an API key"] : [])];
  const ways =
    names.length > 1 ? `${names.slice(0, -1).join(", ")} or ${names.at(-1)}` : names[0];
  return (
    <LinkFrame
      onClose={onClose}
      footer={<PrimaryButton onClick={onContinue}>Continue</PrimaryButton>}
    >
      <div className="mb-7 mt-5 flex items-center justify-center gap-3">
        <span className="inline-flex size-12 items-center justify-center rounded-md border border-input bg-background text-xl font-medium">
          {app.trim().charAt(0).toUpperCase()}
        </span>
        <span className="w-7 border-t border-dashed border-input" aria-hidden="true" />
        <img src="/logo-mark.svg" alt="" width={48} height={48} />
      </div>
      <Title className="mb-2 text-center">
        {app} Uses Dari To Connect Your AI {kinds.length > 0 ? "Subscriptions" : "API Keys"}
      </Title>
      <p className="mb-6 text-center text-xs text-faint">
        Returns to {consent.app.redirect_host}
      </p>
      <ul className="border-t border-border">
        <IntroPoint icon={<Zap className="size-4" aria-hidden="true" />} title="Connect In Seconds">
          {kinds.length > 0
            ? `Use what you already pay for: ${ways}.`
            : "Add the API key you already have."}
        </IntroPoint>
        <IntroPoint
          icon={<ShieldCheck className="size-4" aria-hidden="true" />}
          title="You Stay In Control"
        >
          {app} can only send model requests on what you share. It sees your
          Dari email and each shared plan's account email, never a key, and you
          can disconnect it any time.
        </IntroPoint>
      </ul>
    </LinkFrame>
  );
}

function IntroPoint({
  icon,
  title,
  children,
}: {
  icon: ReactNode;
  title: string;
  children: ReactNode;
}) {
  return (
    <li className="flex gap-3 border-b border-border py-4">
      <span className="mt-0.5 text-faint">{icon}</span>
      <div>
        <p className="text-sm font-medium">{title}</p>
        <p className="mt-0.5 text-[13px] text-muted-foreground">{children}</p>
      </div>
    </li>
  );
}

const TILE =
  "flex min-w-0 rounded-md border border-border text-left transition-colors hover:border-foreground/40 hover:bg-foreground/5 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring";

// What to connect: a tile per kind of plan, and one per API key provider.
export function LinkSelectStep({
  consent,
  onSubscription,
  onKey,
  onBack,
  onClose,
}: {
  consent: LinkConsent;
  onSubscription: (kind: SubscriptionOAuthProvider) => void;
  onKey: (provider: LinkKeyProvider) => void;
  onBack: () => void;
  onClose: () => void;
}) {
  const kinds = consent.connectable;
  const keys = consent.key_providers;
  const both = kinds.length > 0 && keys.length > 0;
  return (
    <LinkFrame onBack={onBack} onClose={onClose}>
      <Title>
        {kinds.length === 0
          ? "Add An API Key"
          : keys.length === 0
            ? "Select Your Subscription"
            : "Choose What To Connect"}
      </Title>
      {kinds.length > 0 ? (
        <>
          {both ? <p className="mb-2 text-xs text-faint">Subscriptions</p> : null}
          <div className="grid grid-cols-2 gap-2">
            {kinds.map((kind) => (
              <button
                key={kind}
                type="button"
                onClick={() => onSubscription(kind)}
                className={cn(TILE, "flex-col items-start gap-3 px-3 pb-3 pt-3.5")}
              >
                <LinkLogo id={kind} name={LINK_KINDS[kind].name} className="size-5" />
                <span className="min-w-0">
                  <span className="block text-sm font-medium">{LINK_KINDS[kind].name}</span>
                  <span className="block text-xs text-faint">{LINK_KINDS[kind].plan}</span>
                </span>
              </button>
            ))}
          </div>
        </>
      ) : null}
      {keys.length > 0 ? (
        <>
          {both ? <p className="mb-2 mt-5 text-xs text-faint">API Keys</p> : null}
          <div className="grid grid-cols-2 gap-2">
            {keys.map((provider) => (
              <button
                key={provider.id}
                type="button"
                onClick={() => onKey(provider)}
                className={cn(TILE, "items-center gap-2.5 px-3 py-2.5")}
              >
                <LinkLogo id={provider.id} name={provider.name} className="size-4" />
                <span className="truncate text-[13px] font-medium">{provider.name}</span>
              </button>
            ))}
          </div>
        </>
      ) : null}
    </LinkFrame>
  );
}

// One provider's API key, pasted once.
export function LinkKeyStep({
  appName,
  provider,
  apiKey,
  submitting,
  error,
  onKeyChange,
  onSubmit,
  onBack,
  onClose,
}: {
  appName: string;
  provider: LinkKeyProvider;
  apiKey: string;
  submitting: boolean;
  error: string | null;
  onKeyChange: (value: string) => void;
  onSubmit: () => void;
  onBack: () => void;
  onClose: () => void;
}) {
  return (
    <LinkFrame
      onBack={onBack}
      onClose={onClose}
      busy={submitting}
      onSubmit={onSubmit}
      footer={
        <PrimaryButton type="submit" busy={submitting} disabled={!apiKey.trim()}>
          {submitting ? "Checking Key…" : "Add Key"}
        </PrimaryButton>
      }
    >
      <Who id={provider.id} name={provider.name} />
      <Title>Add Your {provider.name} API Key</Title>
      <label htmlFor="link-api-key" className="mb-2 block text-[13px] font-medium">
        API Key
      </label>
      <Input
        id="link-api-key"
        type="password"
        autoComplete="off"
        spellCheck={false}
        autoFocus
        value={apiKey}
        disabled={submitting}
        onChange={(event) => onKeyChange(event.target.value)}
        placeholder="Paste Key"
        className="font-mono placeholder:font-sans"
      />
      <p className="mt-2.5 text-xs text-faint">
        Dari keeps the key and uses it only for the apps you allow. {appName} never
        sees it.
      </p>
      <StepError message={error} />
    </LinkFrame>
  );
}

// A subscription's sign-in, inside the card. It starts as the step opens, so
// a device code shows at once and is polled until the user approves it at the
// provider; a code to paste back is finished with Continue.
export function LinkSubscriptionStep({
  organizationId,
  kind,
  onSaved,
  onBack,
  onClose,
}: {
  organizationId: string;
  kind: SubscriptionOAuthProvider;
  onSaved: (credential: OrganizationCredential) => void;
  onBack: () => void;
  onClose: () => void;
}) {
  const oauth = useSubscriptionOAuth(organizationId, kind);
  const flow = oauth.flow;
  const onSavedRef = useRef(onSaved);
  onSavedRef.current = onSaved;
  // The device code whose polling stopped on an error; Continue takes over.
  const [stoppedFor, setStoppedFor] = useState<string | null>(null);

  const started = useRef(false);
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    void oauth.start();
  }, []);

  useEffect(() => {
    if (!flow?.user_code || stoppedFor === flow.session_token) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const check = async () => {
      const outcome = await oauth.poll(flow);
      if (stopped) return;
      if (outcome === "pending") timer = setTimeout(check, DEVICE_POLL_MS);
      else if (outcome) onSavedRef.current(outcome);
      else setStoppedFor(flow.session_token);
    };
    timer = setTimeout(check, DEVICE_POLL_MS);
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
    // oauth.poll reads only the flow it is given.
  }, [flow, stoppedFor]);

  async function finish() {
    const saved = await oauth.complete();
    if (saved) onSaved(saved);
  }

  return (
    <LinkSubscriptionView
      kind={kind}
      flow={flow}
      polling={Boolean(flow?.user_code) && stoppedFor !== flow?.session_token}
      response={oauth.response}
      completing={oauth.completing}
      error={oauth.error}
      onResponseChange={oauth.setResponse}
      onRetry={() => void oauth.start()}
      onContinue={() => void finish()}
      onBack={onBack}
      onClose={onClose}
    />
  );
}

export function LinkSubscriptionView({
  kind,
  flow,
  polling,
  response,
  completing,
  error,
  onResponseChange,
  onRetry,
  onContinue,
  onBack,
  onClose,
}: {
  kind: SubscriptionOAuthProvider;
  flow: SubscriptionOAuthStart | null;
  polling: boolean;
  response: string;
  completing: boolean;
  error: string | null;
  onResponseChange: (value: string) => void;
  onRetry: () => void;
  onContinue: () => void;
  onBack: () => void;
  onClose: () => void;
}) {
  const { name, at } = LINK_KINDS[kind];
  const head = (
    <>
      <Who id={kind} name={name} />
      <Title>Sign In To {name}</Title>
    </>
  );
  const openLink = (primary: boolean) => (
    <Button asChild variant={primary ? "default" : "outline"} size={primary ? "lg" : "default"} className={primary ? "w-full" : undefined}>
      <a href={flow?.authorization_url} target="_blank" rel="noopener noreferrer">
        Open {name}
        <ExternalLink className="ml-2 size-3.5" aria-hidden="true" />
      </a>
    </Button>
  );
  const continueButton = (
    <PrimaryButton
      type="submit"
      busy={completing}
      disabled={!flow || (!flow.user_code && !response.trim())}
    >
      {completing ? "Connecting…" : "Continue"}
    </PrimaryButton>
  );

  // Starting, or it failed to start.
  if (!flow) {
    return (
      <LinkFrame
        onBack={onBack}
        onClose={onClose}
        footer={error ? <PrimaryButton onClick={onRetry}>Try Again</PrimaryButton> : undefined}
      >
        {head}
        {error ? null : (
          <p className="flex items-center gap-2 text-sm text-muted-foreground">
            <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
            Starting sign-in…
          </p>
        )}
        <StepError message={error} />
      </LinkFrame>
    );
  }

  if (flow.user_code) {
    return (
      <LinkFrame
        onBack={onBack}
        onClose={onClose}
        busy={completing}
        onSubmit={onContinue}
        footer={polling ? openLink(true) : continueButton}
      >
        {head}
        <p className="mb-3 text-sm text-muted-foreground">
          Enter this code at {at} to approve.
        </p>
        <p className="mb-3 select-all rounded-lg border border-border bg-foreground/[0.03] px-3 py-4 text-center font-mono text-xl font-medium tracking-widest">
          {flow.user_code}
        </p>
        <p className="mb-4 text-xs text-faint">
          The code expires in 15 minutes. Only enter it if you started this
          connection.
        </p>
        {polling ? (
          <p role="status" className="flex items-center gap-2.5 text-[13px] text-muted-foreground">
            <Loader2 className="size-3.5 shrink-0 animate-spin" aria-hidden="true" />
            Waiting for your approval. This window continues on its own.
          </p>
        ) : (
          <div>{openLink(false)}</div>
        )}
        <StepError message={error} />
      </LinkFrame>
    );
  }

  return (
    <LinkFrame
      onBack={onBack}
      onClose={onClose}
      busy={completing}
      onSubmit={onContinue}
      footer={continueButton}
    >
      {head}
      <NumberedStep n={1}>
        <p className="mb-2.5 text-sm text-muted-foreground">Sign in at {at} and approve.</p>
        {openLink(false)}
      </NumberedStep>
      <NumberedStep n={2}>
        <label
          htmlFor="link-authorization-code"
          className="mb-2.5 block text-sm text-muted-foreground"
        >
          Paste the code {at} shows you.
        </label>
        <Input
          id="link-authorization-code"
          autoComplete="off"
          autoCapitalize="off"
          spellCheck={false}
          value={response}
          disabled={completing}
          onChange={(event) => onResponseChange(event.target.value)}
          placeholder="Paste Code"
          className="font-mono placeholder:font-sans"
        />
      </NumberedStep>
      <StepError message={error} />
    </LinkFrame>
  );
}

function NumberedStep({ n, children }: { n: number; children: ReactNode }) {
  return (
    <div className="mb-5 flex gap-3">
      <span className="inline-flex size-5 shrink-0 items-center justify-center rounded-sm bg-foreground/[0.07] text-xs text-muted-foreground">
        {n}
      </span>
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}

function planLogoId(plan: LinkConsentPlan): string {
  return plan.kind === "api_key" ? plan.provider : plan.kind;
}

// The user's plans and keys, ticked: one button shares them with the app.
export function LinkShareStep({
  request,
  consent,
  email,
  selected,
  saveHistory,
  submitting,
  error,
  onToggle,
  onSaveHistoryChange,
  onRemove,
  onConnectAnother,
  onSwitchAccount,
  onAllow,
  onDeny,
}: {
  request: LinkAuthorizeRequest;
  consent: LinkConsent;
  email: string;
  selected: ReadonlySet<string>;
  saveHistory: boolean;
  submitting: boolean;
  error: string | null;
  onToggle: (id: string) => void;
  onSaveHistoryChange: (value: boolean) => void;
  onRemove: (plan: LinkConsentPlan) => void;
  onConnectAnother: () => void;
  onSwitchAccount: () => void;
  onAllow: () => void;
  onDeny: () => void;
}) {
  const app = consent.app.name;
  const updating = consent.grant !== null;
  // Plans the app can use first.
  const plans = [...consent.plans].sort((a, b) => Number(!a.usable) - Number(!b.usable));
  const canConnect = consent.connectable.length > 0 || consent.key_providers.length > 0;
  const chosen = plans.filter((plan) => plan.usable && selected.has(plan.id)).length;
  return (
    <LinkFrame
      onClose={onDeny}
      busy={submitting}
      footer={
        <>
          <PrimaryButton busy={submitting} disabled={chosen === 0} onClick={onAllow}>
            {submitting ? (updating ? "Saving…" : "Connecting…") : updating ? "Save" : "Allow"}
          </PrimaryButton>
          <Button
            type="button"
            variant="ghost"
            className="mt-2 w-full text-muted-foreground hover:text-foreground"
            disabled={submitting}
            onClick={onDeny}
          >
            {updating ? "Cancel" : "Deny"}
          </Button>
          <p className="mt-3 text-center text-xs text-faint">
            Returns to {consent.app.redirect_host}. Signed in as {email}.{" "}
            <button
              type="button"
              onClick={onSwitchAccount}
              disabled={submitting}
              className="rounded-sm underline decoration-foreground/35 underline-offset-4 hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
            >
              Switch Account
            </button>
          </p>
        </>
      }
    >
      <Title>{updating ? `Update Plans For ${app}` : `Share With ${app}`}</Title>
      {plans.length === 0 ? (
        <p className="mb-2 text-sm text-muted-foreground">
          Connect a subscription or key for {app} to use.
        </p>
      ) : (
        <ul className="space-y-2">
          {plans.map((plan) => (
            <li key={plan.id}>
              <PlanRow
                plan={plan}
                notes={linkPlanNotes(plan, app, request.purposes)}
                checked={plan.usable && selected.has(plan.id)}
                disabled={submitting}
                onToggle={() => onToggle(plan.id)}
                onRemove={() => onRemove(plan)}
              />
            </li>
          ))}
        </ul>
      )}
      {canConnect ? (
        <button
          type="button"
          onClick={onConnectAnother}
          disabled={submitting}
          className="-ml-2 mt-2 inline-flex h-8 items-center gap-2 self-start rounded-md px-2 text-[13px] font-medium text-muted-foreground transition-colors hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-50"
        >
          <Plus className="size-4" aria-hidden="true" />
          Connect Another
        </button>
      ) : null}
      <label className="mt-4 flex min-h-11 cursor-pointer items-center justify-between gap-4 border-t border-border pt-3">
        <span className="inline-flex items-center gap-1.5 text-sm">
          Save Conversation History
          <HelpTooltip label="About Saving Conversation History">
            Off: Dari keeps only routing data for this app's requests, never
            prompts or responses. On: they appear in your Activity.
          </HelpTooltip>
        </span>
        <Checkbox
          checked={saveHistory}
          disabled={submitting}
          onChange={(event) => onSaveHistoryChange(event.target.checked)}
          aria-label="Save conversation history"
        />
      </label>
      <StepError message={error} />
    </LinkFrame>
  );
}

function PlanRow({
  plan,
  notes,
  checked,
  disabled,
  onToggle,
  onRemove,
}: {
  plan: LinkConsentPlan;
  notes: string[];
  checked: boolean;
  disabled: boolean;
  onToggle: () => void;
  onRemove: () => void;
}) {
  const label = plan.label ?? plan.account_email ?? plan.title;
  return (
    <div
      className={cn(
        "flex items-center gap-3 rounded-md border p-3 transition-colors",
        !plan.usable
          ? "border-border"
          : checked
            ? "border-foreground/40 bg-foreground/5"
            : "border-border hover:bg-foreground/5",
      )}
    >
      <label
        className={cn(
          "flex min-w-0 flex-1 items-center gap-3",
          plan.usable ? "cursor-pointer" : "opacity-60",
        )}
      >
        <LinkLogo id={planLogoId(plan)} name={plan.title} className="size-5" />
        <span className="min-w-0 flex-1">
          <span className="block text-sm font-medium">{plan.title}</span>
          {notes.length > 0 ? (
            <span className="block text-xs text-faint [overflow-wrap:anywhere]">
              {notes.join(" · ")}
            </span>
          ) : null}
        </span>
        <Checkbox
          checked={checked}
          disabled={disabled || !plan.usable}
          onChange={onToggle}
          aria-label={`Share ${plan.title} ${label}`}
        />
      </label>
      <button
        type="button"
        aria-label={`Remove ${plan.title} ${label}`}
        disabled={disabled}
        onClick={onRemove}
        className={cn(ICON_BUTTON, "-mr-1.5 size-7 text-faint")}
      >
        <Trash2 className="size-3.5" aria-hidden="true" />
      </button>
    </div>
  );
}

// What the user is about to delete, and the one button that deletes it.
export function LinkRemoveStep({
  plan,
  removing,
  error,
  onRemove,
  onBack,
  onClose,
}: {
  plan: LinkConsentPlan;
  removing: boolean;
  error: string | null;
  onRemove: () => void;
  onBack: () => void;
  onClose: () => void;
}) {
  const key = plan.kind === "api_key";
  return (
    <LinkFrame
      onBack={onBack}
      onClose={onClose}
      busy={removing}
      footer={
        <PrimaryButton variant="destructive" busy={removing} onClick={onRemove}>
          {removing ? "Removing…" : "Remove"}
        </PrimaryButton>
      }
    >
      <Who id={planLogoId(plan)} name={plan.title} />
      <Title className="mb-2">
        Remove {plan.title}
        {key ? " API Key" : ""}
      </Title>
      {plan.label ?? plan.account_email ? (
        <p className="mb-4 text-sm text-muted-foreground">
          {plan.label ?? plan.account_email}
        </p>
      ) : null}
      <p className="text-sm text-muted-foreground">
        Dari deletes {key ? "this key" : "the sign-in it holds for this plan"}. Every
        app you shared it with stops using it.
      </p>
      <StepError message={error} />
    </LinkFrame>
  );
}

// Approved: the code goes back to the app and the popup closes.
export function LinkDoneStep({ appName, updated }: { appName: string; updated: boolean }) {
  return (
    <LinkFrame>
      <div className="flex flex-1 flex-col items-center justify-center pb-16 text-center">
        <span className="mb-5 inline-flex size-11 items-center justify-center rounded-md border border-brand/40 bg-brand/10 text-brand">
          <Check className="size-5" aria-hidden="true" />
        </span>
        <Title className="mb-2">{updated ? "Saved" : "Connected"}</Title>
        <p className="text-sm text-muted-foreground">Returning to {appName}…</p>
      </div>
    </LinkFrame>
  );
}
