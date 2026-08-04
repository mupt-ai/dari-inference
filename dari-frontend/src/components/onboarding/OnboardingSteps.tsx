import type { FormEvent } from "react";
import { ArrowRight, Check, Copy } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { IssuedOrganizationApiKey } from "@/lib/auth";
import { cn } from "@/lib/utils";

import {
  AGENT_TOOLS,
  DOCS_QUICKSTART_URL,
  KEY_PLACEHOLDER,
  SNIPPET_LANGUAGES,
  type AgentTool,
  type SnippetLanguage,
} from "./onboardingConfig";

export function WelcomeStep() {
  const tasks = [
    {
      title: "Create A Routing Key",
      detail: "Routing keys authenticate traffic to the router endpoint.",
    },
    {
      title: "Send Your First Request",
      detail: "Use the default /v1 router — no configuration needed.",
    },
    {
      title: "Connect A Coding Agent",
      detail: "Optional: route Claude Code, Codex, or Pi through Dari.",
    },
    {
      title: "Customize With Your Own Router",
      detail: "Pick models, provider keys, and evals when you're ready.",
    },
  ];

  return (
    <div className="space-y-4">
      <div>
        <h3 className="text-sm font-medium">One Endpoint, Every Model</h3>
        <p className="mt-1 text-sm text-muted-foreground">
          Dari gives you an OpenAI-compatible endpoint that routes each request
          to the best model for the job. No SDK changes — point your existing
          client at Dari and go.
        </p>
      </div>
      <ol className="divide-y divide-border border border-border">
        {tasks.map((item, index) => (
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
  );
}

export function RoutingKeyStep({
  issued,
  canCreateKeys,
  keyLabel,
  creating,
  createError,
  copied,
  copyError,
  onKeyLabelChange,
  onCreateKey,
  onCopy,
  onManualCopy,
}: {
  issued: IssuedOrganizationApiKey | null;
  canCreateKeys: boolean;
  keyLabel: string;
  creating: boolean;
  createError: string | null;
  copied: boolean;
  copyError: string | null;
  onKeyLabelChange: (value: string) => void;
  onCreateKey: (event: FormEvent<HTMLFormElement>) => void;
  onCopy: () => void;
  onManualCopy: () => void;
}) {
  return (
    <div className="space-y-4">
      <div>
        <h3 className="text-sm font-medium">Create A Routing Key</h3>
        <p className="mt-1 text-sm text-muted-foreground">
          This key authorizes requests to the router endpoint. The full key is
          shown only once, right after creation.
        </p>
      </div>
      {issued ? (
        <div className="border border-brand/60 bg-brand/5 p-4">
          <p className="text-sm font-medium">Copy Your Key Now</p>
          <p className="mt-1 text-xs text-muted-foreground">
            Store it somewhere safe — you won't be able to retrieve it again.
            It's also pre-filled into the next step's code snippet.
          </p>
          <div className="mt-3 flex items-stretch gap-2">
            <div
              role="textbox"
              aria-label="New Routing API Key"
              tabIndex={0}
              onCopy={onManualCopy}
              className="min-w-0 flex-1 select-all border border-border bg-card px-3 py-2 font-mono text-xs text-foreground outline-none focus-visible:ring-1 focus-visible:ring-ring"
            >
              <code className="break-all">{issued.api_key}</code>
            </div>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={onCopy}
              className="h-auto shrink-0"
            >
              {copied ? (
                <Check className="mr-1.5 h-3 w-3 text-brand" />
              ) : (
                <Copy className="mr-1.5 h-3 w-3" />
              )}
              {copied ? "Copied" : "Copy"}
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
            Creating API keys requires an owner or admin role in this
            organization. Once you have a key, continue — the next steps show
            where it goes.
          </p>
        </div>
      ) : (
        <form onSubmit={onCreateKey} className="space-y-4">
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
              onChange={(event) => onKeyLabelChange(event.target.value)}
              placeholder="e.g. Local Development"
              disabled={creating}
              maxLength={255}
            />
          </div>
          {createError ? (
            <p className="text-xs text-destructive-foreground">{createError}</p>
          ) : null}
          <Button
            type="submit"
            size="sm"
            disabled={creating || !keyLabel.trim()}
          >
            {creating ? "Creating…" : "Create Routing Key"}
          </Button>
          <p className="text-xs text-muted-foreground">
            Already have a routing key? Continue and use it in the next step
            instead.
          </p>
        </form>
      )}
    </div>
  );
}

export function FirstRequestStep({
  language,
  snippet,
  hasIssuedKey,
  copied,
  copyError,
  onLanguageChange,
  onCopy,
}: {
  language: SnippetLanguage;
  snippet: string;
  hasIssuedKey: boolean;
  copied: boolean;
  copyError: string | null;
  onLanguageChange: (language: SnippetLanguage) => void;
  onCopy: () => void;
}) {
  return (
    <div className="space-y-4">
      <div>
        <h3 className="text-sm font-medium">Send Your First Request</h3>
        <p className="mt-1 text-sm text-muted-foreground">
          The default router is live at <code>/v1</code> with a Dari-managed
          model set. Use <code>dari/routing</code> as the model and Dari picks
          the right one per request.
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
            onClick={() => onLanguageChange(item.value)}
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
      <SnippetPanel
        snippet={snippet}
        copied={copied}
        copyLabel="Copy Code Snippet"
        maxHeightClass="max-h-56"
        onCopy={onCopy}
      />
      {snippet ? (
        <p className="text-xs text-muted-foreground">
          {hasIssuedKey
            ? "Your new routing key is embedded in this snippet."
            : `Replace ${KEY_PLACEHOLDER} with a routing key from the API Keys page.`}
        </p>
      ) : null}
      <p className="text-xs text-muted-foreground">
        The response's{" "}
        <code className="text-foreground">dari_routing.selected_model</code>{" "}
        field shows which model handled the request.
      </p>
      <CopyError message={copyError} />
    </div>
  );
}

export function CodingAgentsStep({
  agentTool,
  snippet,
  hasIssuedKey,
  copied,
  copyError,
  onAgentToolChange,
  onCopy,
}: {
  agentTool: AgentTool;
  snippet: string;
  hasIssuedKey: boolean;
  copied: boolean;
  copyError: string | null;
  onAgentToolChange: (tool: AgentTool) => void;
  onCopy: () => void;
}) {
  return (
    <div className="space-y-4">
      <div>
        <h3 className="text-sm font-medium">Connect A Coding Agent</h3>
        <p className="mt-1 text-sm text-muted-foreground">
          Optional — point Claude Code, Codex, or Pi at the router and every
          session gets per-request model routing. Skip this if you only need
          the API.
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
            onClick={() => onAgentToolChange(item.value)}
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
      <SnippetPanel
        snippet={snippet}
        copied={copied}
        copyLabel="Copy Agent Setup"
        maxHeightClass="max-h-64"
        onCopy={onCopy}
      />
      {snippet ? (
        <p className="text-xs text-muted-foreground">
          {hasIssuedKey
            ? "Your new routing key is embedded in this snippet."
            : "Replace dari_... with a routing key from the API Keys page."}{" "}
          Watch each model selection under Activity.
        </p>
      ) : null}
      <CopyError message={copyError} />
    </div>
  );
}

export function NextStepsStep({
  canCreateKeys,
  canBrowseTemplates,
  onFinishTo,
}: {
  canCreateKeys: boolean;
  canBrowseTemplates: boolean;
  onFinishTo: (path: string) => void;
}) {
  return (
    <div className="space-y-4">
      <div>
        <h3 className="text-sm font-medium">You're Set Up</h3>
        <p className="mt-1 text-sm text-muted-foreground">
          The default <code>/v1</code> router works out of the box with a
          Dari-managed model set. When you want control over models, provider
          keys, or evals, create a router of your own.
        </p>
      </div>
      <div className="flex flex-wrap gap-2">
        {canCreateKeys ? (
          <Button
            type="button"
            size="sm"
            onClick={() => onFinishTo("/routers/new")}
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
            onClick={() => onFinishTo("/routers/templates")}
          >
            Browse Templates
          </Button>
        ) : null}
      </div>
      <p className="text-xs text-muted-foreground">
        Full walkthroughs, streaming, and coding-agent setup live in the{" "}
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
  );
}

function SnippetPanel({
  snippet,
  copied,
  copyLabel,
  maxHeightClass,
  onCopy,
}: {
  snippet: string;
  copied: boolean;
  copyLabel: string;
  maxHeightClass: "max-h-56" | "max-h-64";
  onCopy: () => void;
}) {
  return (
    <div className="relative">
      <pre
        className={cn(
          maxHeightClass,
          "min-w-0 overflow-auto whitespace-pre border border-border bg-muted/40 px-3 py-2 pr-12 font-mono text-xs text-foreground"
        )}
      >
        <code>{snippet || "Routing URL Not Configured"}</code>
      </pre>
      {snippet ? (
        <Button
          type="button"
          variant="ghost"
          size="sm"
          aria-label={copyLabel}
          onClick={onCopy}
          className={cn(
            "absolute right-1.5 top-1.5 h-7 gap-1.5 border border-border bg-background px-1.5 text-xs text-muted-foreground hover:text-foreground",
            copied && "text-brand hover:text-brand"
          )}
        >
          {copied ? (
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
  );
}

function CopyError({ message }: { message: string | null }) {
  return message ? (
    <p className="text-xs text-destructive-foreground">{message}</p>
  ) : null;
}
