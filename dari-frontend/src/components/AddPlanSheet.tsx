import { useState } from "react";
import {
  Check,
  ChevronRight,
  Copy,
  ExternalLink,
  KeyRound,
} from "lucide-react";

import { LinkList, LinkRow, LinkSheet, LinkTile } from "@/components/link-ui";
import { Button } from "@/components/ui/button";
import { ProviderLogo } from "@/components/ProviderLogo";
import { type SubscriptionOAuthProvider } from "@/lib/auth";
import { copyTextToClipboard } from "@/lib/utils";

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

// The command that connects a plan on the user's computer, where every plan
// lives now.
function connectCommand(config: SubscriptionProviderConfig): string {
  return `dari accounts subscription connect ${config.cliName}`;
}

/**
 * Adding a plan, as Link's Add A Plan: pick the subscription, then connect it
 * on the user's computer, where its sign-in stays; Dari holds no subscription
 * plans. `provider` opens on that one, as a `?buy=` link does. With
 * `onPickKey`, it offers an API key last.
 */
export function AddPlanSheet({
  provider = null,
  onPickKey,
  onClose,
}: {
  provider?: SubscriptionOAuthProvider | null;
  onPickKey?: () => void;
  onClose: () => void;
}) {
  const [picked, setPicked] = useState(provider);
  const config = SUBSCRIPTION_PROVIDERS.find(
    (item) => item.provider === picked,
  );
  if (!config) {
    return (
      <LinkSheet title="Add A Plan" onClose={onClose}>
        <LinkList>
          {SUBSCRIPTION_PROVIDERS.map((item) => (
            <button
              key={item.provider}
              type="button"
              onClick={() => setPicked(item.provider)}
              className="block w-full text-left transition-colors hover:bg-foreground/5 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring"
            >
              <LinkRow
                icon={<ProviderLogo id={item.provider} className="size-5" />}
                title={item.title}
                detail={item.vendor}
              >
                <ChevronRight
                  className="size-3.5 text-faint"
                  aria-hidden="true"
                />
              </LinkRow>
            </button>
          ))}
          {onPickKey ? (
            <button
              type="button"
              onClick={onPickKey}
              className="block w-full text-left transition-colors hover:bg-foreground/5 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring"
            >
              <LinkRow
                icon={
                  <LinkTile>
                    <KeyRound />
                  </LinkTile>
                }
                title="API Key"
                detail="OpenAI, Anthropic, OpenRouter, and more"
              >
                <ChevronRight
                  className="size-3.5 text-faint"
                  aria-hidden="true"
                />
              </LinkRow>
            </button>
          ) : null}
        </LinkList>
      </LinkSheet>
    );
  }
  return <ConnectStep config={config} onClose={onClose} />;
}

// One step, as Link's: the plan's mark, the command on one line, and one
// button that copies it.
function ConnectStep({
  config,
  onClose,
}: {
  config: SubscriptionProviderConfig;
  onClose: () => void;
}) {
  const command = connectCommand(config);
  const [copied, setCopied] = useState(false);
  async function copy() {
    if (!(await copyTextToClipboard(command))) return;
    setCopied(true);
    window.setTimeout(() => setCopied(false), 2000);
  }
  return (
    <LinkSheet
      title={`Add ${config.title}`}
      icon={<ProviderLogo id={config.provider} className="size-6" />}
      onClose={onClose}
      footer={
        <>
          <Button
            type="button"
            size="lg"
            className="h-11 w-full text-[15px]"
            onClick={copy}
          >
            {copied ? (
              <Check className="mr-2 size-4" aria-hidden="true" />
            ) : (
              <Copy className="mr-2 size-4" aria-hidden="true" />
            )}
            {copied ? "Copied" : "Copy Command"}
          </Button>
          <span role="status" className="sr-only">
            {copied ? "Command copied" : ""}
          </span>
          {config.buyUrl ? (
            <a
              href={config.buyUrl}
              target="_blank"
              rel="noreferrer"
              className="mx-auto mt-3 flex w-fit items-center gap-1.5 px-2 py-1 text-[13px] text-muted-foreground transition-colors hover:text-foreground"
            >
              Subscribe At {config.vendor}
              <ExternalLink className="size-3" aria-hidden="true" />
            </a>
          ) : null}
        </>
      }
    >
      <p className="mb-6 text-center text-sm text-muted-foreground">
        Run this on your computer. Your sign-in stays there.
      </p>
      <code className="block overflow-x-auto whitespace-nowrap rounded-lg border border-border bg-foreground/[0.03] px-3 py-2.5 text-center font-mono text-xs text-foreground [scrollbar-width:none]">
        {command}
      </code>
    </LinkSheet>
  );
}
