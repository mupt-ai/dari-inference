import { useEffect, useRef, useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { ArrowLeft, ArrowRight, Check, Copy, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { DIALOG_OVERLAY_CLASS } from "@/components/ui/dialog-classes";
import { Input } from "@/components/ui/input";
import { createApiKey, type IssuedOrganizationApiKey } from "@/lib/auth";
import { ROUTING_URL } from "@/lib/env";
import { cn, copyTextToClipboard, errorMessage } from "@/lib/utils";

const DOCS_QUICKSTART_URL = "https://docs.dari.dev/router/quickstart";
const KEY_PLACEHOLDER = "<ROUTING_API_KEY>";

const STEPS = [
  { key: "welcome", label: "Welcome" },
  { key: "key", label: "Routing Key" },
  { key: "request", label: "First Request" },
  { key: "agents", label: "Coding Agents" },
  { key: "next", label: "Next Steps" },
] as const;

const SNIPPET_LANGUAGES = [
  { value: "curl", label: "cURL" },
  { value: "python", label: "Python" },
  { value: "javascript", label: "JavaScript" },
] as const;
type SnippetLanguage = (typeof SNIPPET_LANGUAGES)[number]["value"];

const AGENT_TOOLS = [
  { value: "claude-code", label: "Claude Code" },
  { value: "codex", label: "Codex" },
  { value: "pi", label: "Pi" },
] as const;
type AgentTool = (typeof AGENT_TOOLS)[number]["value"];

function onboardingStorageKey(organizationId: string): string {
  return `dari.onboardingDismissed.${organizationId}`;
}

export function isOnboardingDismissed(organizationId: string): boolean {
  try {
    return (
      window.localStorage.getItem(onboardingStorageKey(organizationId)) === "1"
    );
  } catch {
    return false;
  }
}

export function markOnboardingDismissed(organizationId: string): void {
  try {
    window.localStorage.setItem(onboardingStorageKey(organizationId), "1");
  } catch {
    // Ignore storage failures (private mode); the wizard just reopens next visit.
  }
}

function routingEndpointBase(): string {
  return ROUTING_URL ? `${ROUTING_URL}/v1` : "";
}

function buildSnippet(
  language: SnippetLanguage,
  endpointBase: string,
  apiKey: string | null
): string {
  const key = apiKey ?? KEY_PLACEHOLDER;
  switch (language) {
    case "curl":
      return `curl -X POST "${endpointBase}/chat/completions" \\
  -H "Authorization: Bearer ${key}" \\
  -H "Content-Type: application/json" \\
  -d '{
    "model": "dari/routing",
    "messages": [
      {"role": "user", "content": "Hello from Dari"}
    ]
  }'`;
    case "python":
      return `from openai import OpenAI

client = OpenAI(
    base_url="${endpointBase}",
    api_key="${key}",
)

response = client.chat.completions.create(
    model="dari/routing",
    messages=[{"role": "user", "content": "Hello from Dari"}],
)
print(response.choices[0].message.content)`;
    case "javascript":
      return `import OpenAI from "openai";

const client = new OpenAI({
  baseURL: "${endpointBase}",
  apiKey: "${key}",
});

const response = await client.chat.completions.create({
  model: "dari/routing",
  messages: [{ role: "user", content: "Hello from Dari" }],
});
console.log(response.choices[0].message.content);`;
  }
}

function buildAgentSnippet(
  tool: AgentTool,
  routingOrigin: string,
  apiKey: string | null
): string {
  const key = apiKey ?? "dari_...";
  switch (tool) {
    case "claude-code":
      return `export DARI_ROUTING_API_KEY="${key}"

ANTHROPIC_BASE_URL="${routingOrigin}" \\
ANTHROPIC_AUTH_TOKEN="$DARI_ROUTING_API_KEY" \\
ANTHROPIC_API_KEY="" \\
CLAUDE_CODE_EFFORT_LEVEL="auto" \\
claude --model dari/routing`;
    case "codex":
      return `export DARI_ROUTING_API_KEY="${key}"

mkdir -p ~/.codex
cat > ~/.codex/dari.config.toml <<'EOF'
model = "dari/routing"
model_provider = "dari"
model_reasoning_summary = "none"

[model_providers.dari]
name = "Dari"
base_url = "${routingOrigin}/v1"
env_key = "DARI_ROUTING_API_KEY"
wire_api = "responses"
EOF

codex --profile dari`;
    case "pi":
      return `export DARI_ROUTING_API_KEY="${key}"

# Writes ~/.pi/agent/models.json only if it doesn't exist; if it does,
# merge the "dari" provider below into it manually.
mkdir -p ~/.pi/agent
[ -f ~/.pi/agent/models.json ] && echo "models.json exists — merge manually" || cat > ~/.pi/agent/models.json <<'EOF'
{
  "providers": {
    "dari": {
      "baseUrl": "${routingOrigin}/v1",
      "api": "openai-completions",
      "apiKey": "$DARI_ROUTING_API_KEY",
      "models": [
        {"id": "dari/routing", "name": "Dari Router", "reasoning": false}
      ]
    }
  }
}
EOF

pi --provider dari --model dari/routing`;
  }
}

export function OnboardingWizard({
  open,
  organizationId,
  canBrowseTemplates,
  canCreateKeys,
  closeRequestCount = 0,
  onDismiss,
}: {
  open: boolean;
  organizationId: string;
  canBrowseTemplates: boolean;
  canCreateKeys: boolean;
  closeRequestCount?: number;
  onDismiss: () => void;
}) {
  const navigate = useNavigate();
  const [stepIndex, setStepIndex] = useState(0);
  const [keyLabel, setKeyLabel] = useState("My First Routing Key");
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [issued, setIssued] = useState<IssuedOrganizationApiKey | null>(null);
  const [language, setLanguage] = useState<SnippetLanguage>("curl");
  const [agentTool, setAgentTool] = useState<AgentTool>("claude-code");
  const [copiedTarget, setCopiedTarget] = useState<string | null>(null);
  const [copyError, setCopyError] = useState<string | null>(null);
  const [confirmingClose, setConfirmingClose] = useState(false);
  const mountedRef = useRef(true);
  const closeEpochRef = useRef(0);
  const issuedRef = useRef<IssuedOrganizationApiKey | null>(null);
  issuedRef.current = issued;
  // True once the user has copied the key (directly or via a snippet that
  // embeds it); closing with an uncopied one-time key asks for confirmation.
  const keySavedRef = useRef(false);
  const pendingCloseRef = useRef<(() => void) | null>(null);
  const createRequestRef = useRef(0);

  // A user who already minted a key has onboarded; never auto-reopen into
  // the create-key form (and a duplicate key) after navigation or unmount.
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (issuedRef.current) markOnboardingDismissed(organizationId);
    };
  }, [organizationId]);

  const openRef = useRef(open);
  openRef.current = open;

  // Warn on refresh/tab close while an uncopied one-time key is showing.
  useEffect(() => {
    function handleBeforeUnload(event: BeforeUnloadEvent) {
      if (openRef.current && issuedRef.current && !keySavedRef.current) {
        event.preventDefault();
        event.returnValue = "";
      }
    }
    window.addEventListener("beforeunload", handleBeforeUnload);
    return () => window.removeEventListener("beforeunload", handleBeforeUnload);
  }, []);

  // Parent-requested closes (e.g. routers appeared while the wizard is
  // open) go through the same unsaved-key guard as user dismissals.
  const handledCloseRequestRef = useRef(closeRequestCount);
  useEffect(() => {
    if (closeRequestCount === handledCloseRequestRef.current) return;
    handledCloseRequestRef.current = closeRequestCount;
    if (openRef.current) requestDismiss();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [closeRequestCount]);

  // Reset on close so a reopen starts fresh — the issued key is shown once
  // and must not redisplay on a later open. The epoch invalidates async work
  // still in flight at close time so it can't re-land state afterwards.
  useEffect(() => {
    if (open) return;
    closeEpochRef.current += 1;
    if (issuedRef.current) markOnboardingDismissed(organizationId);
    keySavedRef.current = false;
    pendingCloseRef.current = null;
    setConfirmingClose(false);
    setCreating(false);
    setStepIndex(0);
    setKeyLabel("My First Routing Key");
    setCreateError(null);
    setIssued(null);
    setLanguage("curl");
    setAgentTool("claude-code");
    setCopiedTarget(null);
    setCopyError(null);
  }, [open, organizationId]);

  const step = STEPS[stepIndex];
  const isLastStep = stepIndex === STEPS.length - 1;
  // Keyboard-isolate the wizard behind the confirm overlay. React 18's
  // types don't know `inert`, hence the cast.
  const inertWhileConfirming = (
    confirmingClose ? { inert: "" } : {}
  ) as React.HTMLAttributes<HTMLDivElement>;
  const endpointBase = routingEndpointBase();
  const snippet = endpointBase
    ? buildSnippet(language, endpointBase, issued?.api_key ?? null)
    : "";
  const agentSnippet = ROUTING_URL
    ? buildAgentSnippet(agentTool, ROUTING_URL, issued?.api_key ?? null)
    : "";

  async function handleCopy(target: string, value: string) {
    const epoch = closeEpochRef.current;
    setCopyError(null);
    const copied = await copyTextToClipboard(value);
    if (!mountedRef.current || epoch !== closeEpochRef.current) return;
    if (!copied) {
      setCopyError(
        "Could not copy to clipboard. Select the text and copy it manually."
      );
      return;
    }
    if (issuedRef.current) keySavedRef.current = true;
    setCopiedTarget(target);
    window.setTimeout(() => {
      setCopiedTarget((current) => (current === target ? null : current));
    }, 2000);
  }

  function requestDismiss(action: () => void = onDismiss) {
    if (issuedRef.current && !keySavedRef.current) {
      // Keep the first pending action if the confirm is already showing.
      if (!confirmingClose) {
        pendingCloseRef.current = action;
        setConfirmingClose(true);
      }
      return;
    }
    action();
  }

  function cancelConfirmClose() {
    pendingCloseRef.current = null;
    setConfirmingClose(false);
  }

  async function handleCreateKey(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = keyLabel.trim();
    if (!trimmed || creating) return;
    setCreating(true);
    setCreateError(null);
    const requestId = ++createRequestRef.current;
    const epoch = closeEpochRef.current;
    const live = () => mountedRef.current && epoch === closeEpochRef.current;
    try {
      const result = await createApiKey(organizationId, trimmed, "routing");
      // If the wizard closed or unmounted mid-request the key still exists;
      // it can be revoked or replaced from the API Keys page.
      if (live()) setIssued(result);
    } catch (e) {
      if (live()) setCreateError(errorMessage(e));
    } finally {
      // Only the latest create may clear the busy flag; a stale request
      // settling must not unlock the form while a newer one is in flight.
      if (mountedRef.current && requestId === createRequestRef.current) {
        setCreating(false);
      }
    }
  }

  function clearCopyState() {
    setCopyError(null);
    setCopiedTarget(null);
  }

  function goToStep(index: number) {
    clearCopyState();
    setStepIndex(index);
  }

  function handleFinishTo(path: string) {
    requestDismiss(() => {
      onDismiss();
      navigate(path);
    });
  }

  return (
    <DialogPrimitive.Root
      open={open}
      onOpenChange={(nextOpen) => {
        if (nextOpen || creating) return;
        // Escape/overlay while the confirm overlay is up cancels the
        // confirm rather than queueing another dismiss.
        if (confirmingClose) {
          cancelConfirmClose();
          return;
        }
        requestDismiss();
      }}
    >
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className={DIALOG_OVERLAY_CLASS} />
        <DialogPrimitive.Content
          className={cn(
            "fixed left-1/2 top-1/2 z-50 w-[calc(100vw-2rem)] max-w-3xl -translate-x-1/2 -translate-y-1/2",
            "border border-border bg-card shadow-lg focus:outline-none",
            "data-[state=open]:animate-in data-[state=closed]:animate-out",
            "data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0",
            "data-[state=closed]:zoom-out-95 data-[state=open]:zoom-in-95"
          )}
        >
          <div {...inertWhileConfirming}>
          <div className="flex items-start justify-between gap-4 border-b border-border px-6 py-4">
            <div>
              <DialogPrimitive.Title className="text-base font-medium text-foreground">
                Get Started With The Dari API
              </DialogPrimitive.Title>
              <DialogPrimitive.Description className="mt-1 text-sm text-muted-foreground">
                Send your first routed request in a couple of minutes.
              </DialogPrimitive.Description>
              <p className="mt-1 text-xs uppercase tracking-widest text-muted-foreground md:hidden">
                Step {stepIndex + 1} Of {STEPS.length}
              </p>
            </div>
            <button
              type="button"
              aria-label="Close Setup Guide"
              onClick={() => {
                if (!creating) requestDismiss();
              }}
              className="-mr-2 -mt-1 inline-flex h-8 w-8 shrink-0 items-center justify-center text-muted-foreground hover:bg-accent hover:text-foreground"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          <div className="flex">
            <aside className="hidden w-48 shrink-0 flex-col gap-1 border-r border-border p-4 md:flex">
              {STEPS.map((item, index) => {
                const done = index < stepIndex;
                const active = index === stepIndex;
                return (
                  <button
                    key={item.key}
                    type="button"
                    disabled={index > stepIndex || creating}
                    onClick={() => goToStep(index)}
                    aria-current={active ? "step" : undefined}
                    className={cn(
                      "flex items-center gap-2 border-l-2 border-transparent px-3 py-2 text-left text-xs transition-colors",
                      active && "border-brand text-brand",
                      done &&
                        "text-foreground hover:border-border hover:text-foreground",
                      !active && !done && "text-muted-foreground/60"
                    )}
                  >
                    <span className="inline-flex w-5 shrink-0 justify-center font-mono">
                      {done ? (
                        <Check className="h-3.5 w-3.5" aria-hidden="true" />
                      ) : (
                        String(index + 1).padStart(2, "0")
                      )}
                    </span>
                    {item.label}
                  </button>
                );
              })}
            </aside>

            <div className="min-h-[380px] min-w-0 flex-1 p-6">
              {step.key === "welcome" ? (
                <div className="space-y-4">
                  <div>
                    <h3 className="text-sm font-medium">
                      One Endpoint, Every Model
                    </h3>
                    <p className="mt-1 text-sm text-muted-foreground">
                      Dari gives you an OpenAI-compatible endpoint that routes
                      each request to the best model for the job. No SDK
                      changes — point your existing client at Dari and go.
                    </p>
                  </div>
                  <ol className="divide-y divide-border border border-border">
                    {[
                      {
                        title: "Create A Routing Key",
                        detail:
                          "Routing keys authenticate traffic to the router endpoint.",
                      },
                      {
                        title: "Send Your First Request",
                        detail:
                          "Use the default /v1 router — no configuration needed.",
                      },
                      {
                        title: "Connect A Coding Agent",
                        detail:
                          "Optional: route Claude Code, Codex, or Pi through Dari.",
                      },
                      {
                        title: "Customize With Your Own Router",
                        detail:
                          "Pick models, provider keys, and evals when you're ready.",
                      },
                    ].map((item, index) => (
                      <li key={item.title} className="flex gap-3 p-3">
                        <span className="font-mono text-xs text-brand">
                          {String(index + 1).padStart(2, "0")}
                        </span>
                        <span className="min-w-0">
                          <span className="block text-sm text-foreground">
                            {item.title}
                          </span>
                          <span className="mt-0.5 block text-xs text-muted-foreground">
                            {item.detail}
                          </span>
                        </span>
                      </li>
                    ))}
                  </ol>
                </div>
              ) : null}

              {step.key === "key" ? (
                <div className="space-y-4">
                  <div>
                    <h3 className="text-sm font-medium">
                      Create A Routing Key
                    </h3>
                    <p className="mt-1 text-sm text-muted-foreground">
                      This key authorizes requests to the router endpoint. The
                      full key is shown only once, right after creation.
                    </p>
                  </div>
                  {issued ? (
                    <div className="border border-brand/60 bg-brand/5 p-4">
                      <p className="text-sm font-medium">Copy Your Key Now</p>
                      <p className="mt-1 text-xs text-muted-foreground">
                        Store it somewhere safe — you won't be able to retrieve
                        it again. It's also pre-filled into the next step's
                        code snippet.
                      </p>
                      <div className="mt-3 flex items-stretch gap-2">
                        <div
                          role="textbox"
                          aria-label="New Routing API Key"
                          tabIndex={0}
                          onCopy={() => {
                            keySavedRef.current = true;
                          }}
                          className="min-w-0 flex-1 select-all border border-border bg-card px-3 py-2 font-mono text-xs text-foreground outline-none focus-visible:ring-1 focus-visible:ring-ring"
                        >
                          <code className="break-all">{issued.api_key}</code>
                        </div>
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          onClick={() => void handleCopy("key", issued.api_key)}
                          className="h-auto shrink-0"
                        >
                          {copiedTarget === "key" ? (
                            <Check className="mr-1.5 h-3 w-3 text-brand" />
                          ) : (
                            <Copy className="mr-1.5 h-3 w-3" />
                          )}
                          {copiedTarget === "key" ? "Copied" : "Copy"}
                        </Button>
                      </div>
                      {copyError ? (
                        <p className="mt-2 text-xs text-destructive-foreground">
                          {copyError}
                        </p>
                      ) : null}
                    </div>
                  ) : !canCreateKeys ? (
                    <div className="border border-border bg-muted/20 p-3">
                      <p className="text-sm font-medium">
                        Ask An Admin For A Routing Key
                      </p>
                      <p className="mt-1 text-xs text-muted-foreground">
                        Creating API keys requires an owner or admin role in
                        this organization. Once you have a key, continue — the
                        next steps show where it goes.
                      </p>
                    </div>
                  ) : (
                    <form onSubmit={handleCreateKey} className="space-y-4">
                      <div className="space-y-2">
                        <label
                          htmlFor="onboarding-key-label"
                          className="text-sm font-medium"
                        >
                          Label
                        </label>
                        <Input
                          id="onboarding-key-label"
                          value={keyLabel}
                          onChange={(event) => setKeyLabel(event.target.value)}
                          placeholder="e.g. Local Development"
                          disabled={creating}
                          maxLength={255}
                        />
                      </div>
                      {createError ? (
                        <p className="text-xs text-destructive-foreground">
                          {createError}
                        </p>
                      ) : null}
                      <Button
                        type="submit"
                        size="sm"
                        disabled={creating || !keyLabel.trim()}
                      >
                        {creating ? "Creating…" : "Create Routing Key"}
                      </Button>
                      <p className="text-xs text-muted-foreground">
                        Already have a routing key? Continue and use it in the
                        next step instead.
                      </p>
                    </form>
                  )}
                </div>
              ) : null}

              {step.key === "request" ? (
                <div className="space-y-4">
                  <div>
                    <h3 className="text-sm font-medium">
                      Send Your First Request
                    </h3>
                    <p className="mt-1 text-sm text-muted-foreground">
                      The default router is live at <code>/v1</code> with a
                      Dari-managed model set. Use <code>dari/routing</code> as
                      the model and Dari picks the right one per request.
                    </p>
                  </div>
                  <div
                    role="group"
                    aria-label="Snippet Language"
                    className="inline-flex divide-x divide-border border border-border text-xs"
                  >
                    {SNIPPET_LANGUAGES.map((item) => (
                      <button
                        key={item.value}
                        type="button"
                        aria-pressed={language === item.value}
                        onClick={() => {
                          clearCopyState();
                          setLanguage(item.value);
                        }}
                        className={cn(
                          "px-3 py-1.5 transition-colors",
                          language === item.value
                            ? "bg-accent text-foreground"
                            : "text-muted-foreground hover:text-foreground"
                        )}
                      >
                        {item.label}
                      </button>
                    ))}
                  </div>
                  <div className="relative">
                    <pre className="max-h-56 min-w-0 overflow-auto whitespace-pre border border-border bg-muted/40 px-3 py-2 pr-12 font-mono text-xs text-foreground">
                      <code>{snippet || "Routing URL Not Configured"}</code>
                    </pre>
                    {snippet ? (
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      aria-label="Copy Code Snippet"
                      onClick={() => void handleCopy("snippet", snippet)}
                      className={cn(
                        "absolute right-1.5 top-1.5 h-7 gap-1.5 border border-border bg-background px-1.5 text-xs text-muted-foreground hover:text-foreground",
                        copiedTarget === "snippet" &&
                          "text-brand hover:text-brand"
                      )}
                    >
                      {copiedTarget === "snippet" ? (
                        <>
                          <Check className="h-3.5 w-3.5" />
                          Copied!
                        </>
                      ) : (
                        <Copy className="h-3.5 w-3.5" />
                      )}
                    </Button>
                    ) : null}
                  </div>
                  {snippet ? (
                    <p className="text-xs text-muted-foreground">
                      {issued
                        ? "Your new routing key is embedded in this snippet."
                        : `Replace ${KEY_PLACEHOLDER} with a routing key from the API Keys page.`}
                    </p>
                  ) : null}
                  <p className="text-xs text-muted-foreground">
                    The response's{" "}
                    <code className="text-foreground">
                      dari_routing.selected_model
                    </code>{" "}
                    field shows which model handled the request.
                  </p>
                  {copyError ? (
                    <p className="text-xs text-destructive-foreground">
                      {copyError}
                    </p>
                  ) : null}
                </div>
              ) : null}

              {step.key === "agents" ? (
                <div className="space-y-4">
                  <div>
                    <h3 className="text-sm font-medium">
                      Connect A Coding Agent
                    </h3>
                    <p className="mt-1 text-sm text-muted-foreground">
                      Optional — point Claude Code, Codex, or Pi at the router
                      and every session gets per-request model routing. Skip
                      this if you only need the API.
                    </p>
                  </div>
                  <div
                    role="group"
                    aria-label="Coding Agent"
                    className="inline-flex divide-x divide-border border border-border text-xs"
                  >
                    {AGENT_TOOLS.map((item) => (
                      <button
                        key={item.value}
                        type="button"
                        aria-pressed={agentTool === item.value}
                        onClick={() => {
                          clearCopyState();
                          setAgentTool(item.value);
                        }}
                        className={cn(
                          "px-3 py-1.5 transition-colors",
                          agentTool === item.value
                            ? "bg-accent text-foreground"
                            : "text-muted-foreground hover:text-foreground"
                        )}
                      >
                        {item.label}
                      </button>
                    ))}
                  </div>
                  <div className="relative">
                    <pre className="max-h-64 min-w-0 overflow-auto whitespace-pre border border-border bg-muted/40 px-3 py-2 pr-12 font-mono text-xs text-foreground">
                      <code>{agentSnippet || "Routing URL Not Configured"}</code>
                    </pre>
                    {agentSnippet ? (
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        aria-label="Copy Agent Setup"
                        onClick={() =>
                          void handleCopy("agent-snippet", agentSnippet)
                        }
                        className={cn(
                          "absolute right-1.5 top-1.5 h-7 gap-1.5 border border-border bg-background px-1.5 text-xs text-muted-foreground hover:text-foreground",
                          copiedTarget === "agent-snippet" &&
                            "text-brand hover:text-brand"
                        )}
                      >
                        {copiedTarget === "agent-snippet" ? (
                          <>
                            <Check className="h-3.5 w-3.5" />
                            Copied!
                          </>
                        ) : (
                          <Copy className="h-3.5 w-3.5" />
                        )}
                      </Button>
                    ) : null}
                  </div>
                  {agentSnippet ? (
                    <p className="text-xs text-muted-foreground">
                      {issued
                        ? "Your new routing key is embedded in this snippet."
                        : "Replace dari_... with a routing key from the API Keys page."}{" "}
                      Watch each model selection under Activity.
                    </p>
                  ) : null}
                  {copyError ? (
                    <p className="text-xs text-destructive-foreground">
                      {copyError}
                    </p>
                  ) : null}
                </div>
              ) : null}

              {step.key === "next" ? (
                <div className="space-y-4">
                  <div>
                    <h3 className="text-sm font-medium">You're Set Up</h3>
                    <p className="mt-1 text-sm text-muted-foreground">
                      The default <code>/v1</code> router works out of the box
                      with a Dari-managed model set. When you want control over
                      models, provider keys, or evals, create a router of your
                      own.
                    </p>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {canCreateKeys ? (
                      <Button
                        type="button"
                        size="sm"
                        onClick={() => handleFinishTo("/routers/new")}
                      >
                        Create Custom Router
                        <ArrowRight className="ml-1 h-4 w-4" />
                      </Button>
                    ) : null}
                    {canBrowseTemplates ? (
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={() => handleFinishTo("/routers/templates")}
                      >
                        Browse Templates
                      </Button>
                    ) : null}
                  </div>
                  <p className="text-xs text-muted-foreground">
                    Full walkthroughs, streaming, and coding-agent setup live
                    in the{" "}
                    <a
                      href={DOCS_QUICKSTART_URL}
                      target="_blank"
                      rel="noreferrer"
                      className="text-foreground underline underline-offset-2 hover:text-brand"
                    >
                      Quickstart docs
                    </a>
                    .
                  </p>
                </div>
              ) : null}
            </div>
          </div>

          <div className="flex items-center justify-between gap-2 border-t border-border px-6 py-4">
            <div>
              {!isLastStep ? (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => requestDismiss()}
                  disabled={creating}
                  className="text-muted-foreground hover:text-foreground"
                >
                  Skip Setup
                </Button>
              ) : null}
            </div>
            <div className="flex gap-2">
              {stepIndex > 0 ? (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={creating}
                  onClick={() => goToStep(stepIndex - 1)}
                >
                  <ArrowLeft className="mr-1 h-4 w-4" />
                  Back
                </Button>
              ) : null}
              {isLastStep ? (
                <Button type="button" size="sm" onClick={() => requestDismiss()}>
                  Finish
                </Button>
              ) : (
                <Button
                  type="button"
                  size="sm"
                  disabled={creating}
                  onClick={() => goToStep(stepIndex + 1)}
                >
                  Continue
                  <ArrowRight className="ml-1 h-4 w-4" />
                </Button>
              )}
            </div>
          </div>
          </div>
          {confirmingClose ? (
            <div
              role="alertdialog"
              aria-modal="true"
              aria-label="Close Without Copying Your Key?"
              className="absolute inset-0 z-20 flex items-center justify-center bg-black/60 p-6"
            >
              <div className="w-full max-w-md border border-border bg-card p-6">
                <p className="text-base font-medium">
                  Close Without Copying Your Key?
                </p>
                <p className="mt-2 text-sm text-muted-foreground">
                  Your new routing key hasn't been copied and is shown only
                  once — it can't be retrieved later. You can revoke it and
                  create another from the API Keys page.
                </p>
                <div className="mt-5 flex justify-end gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    autoFocus
                    onClick={cancelConfirmClose}
                  >
                    Go Back
                  </Button>
                  <Button
                    type="button"
                    variant="destructive"
                    size="sm"
                    onClick={() => {
                      const action = pendingCloseRef.current ?? onDismiss;
                      pendingCloseRef.current = null;
                      setConfirmingClose(false);
                      action();
                    }}
                  >
                    Close Anyway
                  </Button>
                </div>
              </div>
            </div>
          ) : null}
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}
