import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { Check, Copy, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  DIALOG_CONTENT_CLASS,
  DIALOG_OVERLAY_CLASS,
} from "@/components/ui/dialog-classes";
import { cn, copyTextToClipboard } from "@/lib/utils";

import { OnboardingPicker } from "./OnboardingPicker";
import {
  AGENT_TOOLS,
  buildAgentSnippet,
  DOCS_QUICKSTART_URL,
  type AgentTool,
} from "./onboardingConfig";

const TEXT_LINK =
  "text-foreground underline decoration-foreground/35 underline-offset-4 transition-colors hover:decoration-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring";

/**
 * What a new organization sees first, on one screen: the two commands that put a coding agent
 * behind Dari, then the two plans it can run on. Calling Dari from your own code is the line at
 * the foot.
 */
export function SetupGuide({
  open,
  onDismiss,
}: {
  open: boolean;
  onDismiss: () => void;
}) {
  return (
    <DialogPrimitive.Root
      open={open}
      onOpenChange={(nextOpen) => {
        if (!nextOpen) onDismiss();
      }}
    >
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className={DIALOG_OVERLAY_CLASS} />
        <DialogPrimitive.Content
          aria-describedby={undefined}
          // The guide opens by itself, so focus goes to the dialog rather than ringing its
          // close button as if someone had tabbed to it.
          onOpenAutoFocus={(event) => {
            event.preventDefault();
            (event.currentTarget as HTMLElement).focus();
          }}
          className={cn(
            DIALOG_CONTENT_CLASS,
            // Wide enough for the install command on one line.
            "max-h-[calc(100dvh-2rem)] w-[calc(100vw-2rem)] max-w-3xl overflow-y-auto p-0",
          )}
        >
          {/* A child of the content, so the agent choice starts over each time the guide opens. */}
          <SetupGuideBody onDismiss={onDismiss} />
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

function SetupGuideBody({ onDismiss }: { onDismiss: () => void }) {
  const [agentTool, setAgentTool] = useState<AgentTool>("claude-code");
  const [copyState, setCopyState] = useState<"idle" | "copied" | "failed">(
    "idle",
  );
  const copiedTimer = useRef<number>();
  useEffect(() => () => window.clearTimeout(copiedTimer.current), []);
  const snippet = buildAgentSnippet(agentTool);

  async function copySetup() {
    const copied = await copyTextToClipboard(snippet);
    window.clearTimeout(copiedTimer.current);
    setCopyState(copied ? "copied" : "failed");
    if (copied) {
      copiedTimer.current = window.setTimeout(() => setCopyState("idle"), 2000);
    }
  }

  return (
    <>
      <div className="px-6 pb-6 pt-5">
        <div className="flex items-center justify-between gap-4">
          <DialogPrimitive.Title className="text-xl font-medium tracking-[-0.02em]">
            Run Your Coding Agent Through Dari
          </DialogPrimitive.Title>
          <DialogPrimitive.Close asChild>
            <button
              type="button"
              aria-label="Close Setup Guide"
              className="-my-1 -mr-2 inline-flex size-8 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
            >
              <X className="size-4" aria-hidden="true" />
            </button>
          </DialogPrimitive.Close>
        </div>

        <OnboardingPicker
          className="mt-5 flex w-fit max-w-full flex-wrap"
          ariaLabel="Coding Agent"
          items={AGENT_TOOLS}
          value={agentTool}
          onChange={(tool) => {
            setCopyState("idle");
            setAgentTool(tool);
          }}
        />
        <div className="mt-3 flex items-center gap-3 rounded-lg border border-border bg-foreground/[0.03] py-3 pl-3.5 pr-2">
          <div className="min-w-0 flex-1 font-mono text-[13px] leading-6">
            {snippet.split("\n").map((command) => (
              <div key={command} className="flex items-start gap-2.5">
                <span aria-hidden="true" className="select-none text-faint">
                  $
                </span>
                <code className="min-w-0 whitespace-pre-wrap break-words">
                  {command}
                </code>
              </div>
            ))}
          </div>
          <button
            type="button"
            aria-label="Copy Agent Setup"
            title={copyState === "copied" ? "Copied" : "Copy Setup"}
            onClick={() => void copySetup()}
            className="inline-flex size-8 shrink-0 items-center justify-center rounded-md text-faint transition-colors hover:bg-foreground/10 hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
          >
            {copyState === "copied" ? (
              <Check className="size-4 text-brand" aria-hidden="true" />
            ) : (
              <Copy className="size-4" aria-hidden="true" />
            )}
          </button>
          <span role="status" className="sr-only">
            {copyState === "copied" ? "Setup copied" : ""}
          </span>
        </div>
        {copyState === "failed" ? (
          <p role="alert" className="mt-2 text-xs text-destructive-foreground">
            Could not copy to clipboard. Select the text and copy it manually.
          </p>
        ) : null}
      </div>

      {/* The same names, prices, and wording as the plans on Usage. */}
      <div className="grid divide-y divide-border border-y border-border sm:grid-cols-2 sm:divide-x sm:divide-y-0">
        <Plan
          name="Gateway"
          price="$0"
          per="/mo"
          summary="Pool your Claude and Codex subscriptions, fall back to your own API keys, or use Dari Managed Billing."
        >
          <Link to="/credentials" onClick={onDismiss}>
            Subscriptions & Keys
          </Link>
        </Plan>
        <Plan
          name="Autorouting"
          price="$20"
          per="/mo for individuals"
          summary="The auto-router picks a model and thinking level for every request."
        >
          <Link to="/usage" onClick={onDismiss}>
            See Plans
          </Link>
        </Plan>
      </div>

      <p className="px-6 py-4 text-[13px] leading-relaxed text-muted-foreground">
        Calling Dari from your own app instead? Create a routing key under{" "}
        <Link to="/api-keys" onClick={onDismiss} className={TEXT_LINK}>
          API Keys
        </Link>
        , then follow the{" "}
        <a
          href={DOCS_QUICKSTART_URL}
          target="_blank"
          rel="noreferrer"
          className={TEXT_LINK}
        >
          API quickstart
        </a>
        .
      </p>
    </>
  );
}

function Plan({
  name,
  price,
  per,
  summary,
  children,
}: {
  name: string;
  price: string;
  per: string;
  summary: string;
  /** The link to where this plan is set up. */
  children: ReactNode;
}) {
  return (
    <div className="flex flex-col p-6">
      <h3 className="font-mono text-[10px] font-medium uppercase tracking-[0.14em] text-faint">
        {name}
      </h3>
      <p className="mt-3 flex items-baseline gap-1.5">
        <span className="text-2xl font-medium tracking-[-0.03em]">{price}</span>
        <span className="text-[13px] text-muted-foreground">{per}</span>
      </p>
      <p className="mt-2 flex-1 text-[13px] leading-relaxed text-muted-foreground">
        {summary}
      </p>
      <Button asChild variant="outline" size="sm" className="mt-5 self-start">
        {children}
      </Button>
    </div>
  );
}
