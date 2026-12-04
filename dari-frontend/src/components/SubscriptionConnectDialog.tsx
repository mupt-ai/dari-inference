import { Fragment, useState } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { Check, Copy, X } from "lucide-react";

import {
  DIALOG_CONTENT_CLASS,
  DIALOG_OVERLAY_CLASS,
} from "@/components/ui/dialog-classes";
import { SubscriptionLogo } from "@/components/SubscriptionLogo";
import { type SubscriptionOAuthProvider } from "@/lib/auth";
import { cn, copyTextToClipboard } from "@/lib/utils";

export type SubscriptionProviderConfig = {
  provider: SubscriptionOAuthProvider;
  title: string;
  // Its name in `dari accounts subscription connect <name>`.
  cliName: string;
  vendor: string;
  // The vendor's plan page, where another account can subscribe.
  buyUrl?: string;
  // Where the signed-in account changes or cancels its plan.
  billingUrl?: string;
};

export const SUBSCRIPTION_PROVIDERS: SubscriptionProviderConfig[] = [
  {
    provider: "openai_codex",
    cliName: "codex",
    title: "Codex",
    vendor: "OpenAI",
    buyUrl: "https://chatgpt.com/#pricing",
    billingUrl: "https://chatgpt.com/#settings/Account",
  },
  {
    provider: "anthropic_claude_code",
    cliName: "claude-code",
    title: "Claude Code",
    vendor: "Anthropic",
    buyUrl: "https://claude.ai/upgrade",
    billingUrl: "https://claude.ai/settings/billing",
  },
  {
    provider: "xai_grok",
    cliName: "grok",
    title: "Grok",
    vendor: "xAI",
    buyUrl: "https://grok.com/plans",
    billingUrl: "https://grok.com/plans",
  },
  {
    provider: "meta_muse",
    cliName: "muse-code",
    title: "Muse Code",
    vendor: "Meta",
    buyUrl: "https://accountscenter.meta.com/muse_code/",
    billingUrl: "https://accountscenter.meta.com/muse_code/",
  },
  {
    provider: "opencode_go",
    cliName: "opencode-go",
    title: "OpenCode Go",
    vendor: "OpenCode",
    buyUrl: "https://opencode.ai/go",
    billingUrl: "https://opencode.ai/console",
  },
  {
    provider: "vercel_token_pass",
    cliName: "vercel-token-pass",
    title: "Vercel Token Pass",
    vendor: "Vercel",
    buyUrl: "https://vercel.com/get/token-pass",
    billingUrl:
      "https://vercel.com/d?to=%2F%5Bteam%5D%2F%7E%2Fai-gateway%2Ftoken-pass",
  },
];

export function subscriptionProvider(
  provider: SubscriptionOAuthProvider,
): SubscriptionProviderConfig {
  return SUBSCRIPTION_PROVIDERS.find((config) => config.provider === provider)!;
}

// The command that connects a plan on the user's computer.
export function localConnectCommand(config: SubscriptionProviderConfig): string {
  return `dari accounts subscription connect ${config.cliName} --on local`;
}

// Dari holds no subscription plans: a plan connects in the Dari CLI on the
// user's computer, so its sign-in never reaches Dari. The dialog shows the
// command to run there.
export function SubscriptionConnectDialog({
  provider,
  onClose,
}: {
  provider: SubscriptionOAuthProvider;
  onClose: () => void;
}) {
  const config = subscriptionProvider(provider);
  const command = localConnectCommand(config);
  const [copied, setCopied] = useState(false);
  async function copy() {
    if (!(await copyTextToClipboard(command))) return;
    setCopied(true);
    window.setTimeout(() => setCopied(false), 2000);
  }
  return (
    <DialogPrimitive.Root
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className={DIALOG_OVERLAY_CLASS} />
        <DialogPrimitive.Content
          aria-describedby={undefined}
          className={cn(
            DIALOG_CONTENT_CLASS,
            "max-h-[calc(100vh-2rem)] max-w-md overflow-y-auto p-0",
          )}
        >
          <div className="flex items-center justify-between gap-4 border-b border-border px-4 py-3">
            <div className="flex min-w-0 items-center gap-2">
              <SubscriptionLogo provider={config.provider} />
              <DialogPrimitive.Title className="text-sm font-medium">
                Add {config.title} Subscription
              </DialogPrimitive.Title>
            </div>
            <DialogPrimitive.Close asChild>
              <button
                type="button"
                aria-label="Close Subscription Dialog"
                className="inline-flex size-7 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                <X className="size-4" aria-hidden="true" />
              </button>
            </DialogPrimitive.Close>
          </div>
          <div className="space-y-3 px-4 py-4">
            <p className="text-xs leading-5 text-muted-foreground">
              {config.title} plans connect on your computer, where your sign-in
              stays. Run this there:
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
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}
