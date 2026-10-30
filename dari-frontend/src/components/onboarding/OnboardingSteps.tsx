import type { FormEvent } from "react";
import { ArrowRight, Check, Copy } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { IssuedOrganizationApiKey } from "@/lib/auth";
import { cn } from "@/lib/utils";
import { OnboardingPicker } from "./OnboardingPicker";

import {
  AGENT_TOOLS,
  type OnboardingPath,
  DOCS_QUICKSTART_URL,
  KEY_PLACEHOLDER,
  SNIPPET_LANGUAGES,
  type AgentTool,
  type SnippetLanguage,
} from "./onboardingConfig";

export function WelcomeStep({ path, onPathChange }: {
  path: OnboardingPath;
  onPathChange: (path: OnboardingPath) => void;
}) {
  return (
    <div className="space-y-4 text-left">
      <h3 className="text-sm font-medium">How Will You Use Dari?</h3>
      <div role="group" aria-label="Setup Path" className="divide-y divide-border border border-border">
        {([
          { value: "agents", title: "Coding Agents", detail: "Claude Code, Codex, Pi, or their desktop apps" },
          { value: "api", title: "API Integration", detail: "Connect your app with an API key" },
        ] as const).map((item) => (
          <button
            key={item.value}
            type="button"
            aria-pressed={path === item.value}
            onClick={() => onPathChange(item.value)}
            className={cn(
              "flex w-full items-start gap-3 p-3 text-left transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
              path === item.value ? "bg-accent text-foreground" : "text-muted-foreground hover:bg-muted/30"
            )}
          >
            <span className="min-w-0 flex-1">
              <span className="block text-sm font-medium">{item.title}</span>
              <span className="mt-1 block text-xs text-muted-foreground">{item.detail}</span>
            </span>
            {path === item.value ? <Check className="h-4 w-4 shrink-0 self-center text-brand" aria-hidden="true" /> : null}
          </button>
        ))}
      </div>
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
          Shown once. Copy it somewhere safe.
        </p>
      </div>
      {issued ? (
        <div className="border border-brand/60 bg-brand/5 p-4">
          <p className="text-sm font-medium">Copy Your Key Now</p>
          <p className="mt-1 text-xs text-muted-foreground">
            You won't be able to retrieve it later.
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
          Try the default router with your key.
        </p>
      </div>
      <OnboardingPicker
        ariaLabel="Snippet Language"
        items={SNIPPET_LANGUAGES}
        value={language}
        onChange={onLanguageChange}
      />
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
  agentTool, snippet, copied, copyError, onAgentToolChange, onCopy,
}: {
  agentTool: AgentTool;
  snippet: string;
  copied: boolean;
  copyError: string | null;
  onAgentToolChange: (tool: AgentTool) => void;
  onCopy: () => void;
}) {
  return (
    <div className="space-y-3 text-left">
      <h3 className="text-sm font-medium">Connect A Coding Agent</h3>
      <div className="border border-border">
        <div className="border-b border-border">
          <OnboardingPicker
            className="flex flex-wrap border-0"
            ariaLabel="Coding Agent"
            items={AGENT_TOOLS}
            value={agentTool}
            onChange={onAgentToolChange}
          />
        </div>
        <div className="flex items-center gap-3 bg-muted/20 px-3 py-3">
          <div className="min-w-0 flex-1 font-mono text-xs leading-5">
            {snippet.split("\n").map((command) => (
              <div key={command} className="flex items-start gap-2">
                <span aria-hidden="true" className="select-none text-muted-foreground">$</span>
                <code className="min-w-0 whitespace-pre-wrap break-all">{command}</code>
              </div>
            ))}
          </div>
          <button
            type="button"
            aria-label="Copy Agent Setup"
            title={copied ? "Copied" : "Copy Setup"}
            onClick={onCopy}
            className="shrink-0 p-1 text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
          >
            {copied ? <Check className="h-4 w-4 text-brand" /> : <Copy className="h-4 w-4" />}
          </button>
          <span role="status" className="sr-only">{copied ? "Setup copied" : ""}</span>
        </div>
      </div>
      <CopyError message={copyError} />
    </div>
  );
}

export function NextStepsStep({
  canCreateKeys,
  onFinishTo,
}: {
  canCreateKeys: boolean;
  onFinishTo: (path: string) => void;
}) {
  return (
    <div className="space-y-4">
      <div>
        <h3 className="text-sm font-medium">Keep Going</h3>
        <p className="mt-1 text-sm text-muted-foreground">
          Create a custom router when you need more control.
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
      </div>
      <p className="text-xs text-muted-foreground">
        More API examples in the{" "}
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
            "absolute right-1.5 top-1/2 -translate-y-1/2 h-7 gap-1.5 bg-transparent px-1.5 text-xs text-muted-foreground hover:text-foreground",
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
