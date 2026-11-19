import { useEffect, useState, type ReactNode } from "react";
import { Link, useOutletContext } from "react-router-dom";
import { ArrowUpRight, Check, Copy } from "lucide-react";

import { HelpTooltip } from "@/components/EvalFormSections";
import { Button } from "@/components/ui/button";
import { ROUTING_URL } from "@/lib/env";
import { listLinkApps, type LinkRegisteredApp } from "@/lib/link";
import { defaultRouterEndpointBase } from "@/lib/routingEndpoints";
import { cn, copyTextToClipboard } from "@/lib/utils";
import type { AppContext } from "@/routes/AppLayout";

const DOCS = "https://docs.dari.dev";

const REFERENCES = [
  { label: "Dari Link Quickstart", href: `${DOCS}/link/quickstart` },
  { label: "Link Web SDK", href: `${DOCS}/link/web` },
  { label: "Link Endpoints", href: `${DOCS}/link/reference/http` },
];

export default function Overview() {
  const { currentOrg } = useOutletContext<AppContext>();
  const [apps, setApps] = useState<LinkRegisteredApp[]>([]);
  useEffect(() => {
    let cancelled = false;
    setApps([]);
    // Someone who may not see the apps keeps the placeholder client id.
    listLinkApps(currentOrg.id).then(
      (items) => {
        if (!cancelled) setApps(items);
      },
      () => undefined,
    );
    return () => {
      cancelled = true;
    };
  }, [currentOrg.id]);
  // The snippets name the newest app that still takes connections.
  const app = apps.filter((item) => item.disabled_at === null).at(-1);
  const baseUrl = defaultRouterEndpointBase(ROUTING_URL);
  // What the app keeps: a server app's refresh token never rotates, so it is
  // all it stores; an app without a secret keeps the whole token set.
  const smallest = app?.confidential
    ? "the button, one endpoint that exchanges the code, and the refresh token stored per user"
    : app
      ? "the button, the code exchange, and the token set kept in the app's storage and given to the client as loadTokens and saveTokens"
      : "the button, the code exchange, and the tokens stored per user: only the refresh token for a server app with a client secret, otherwise the whole token set, given to the client as loadTokens and saveTokens";
  // What a coding agent needs to wire Dari into the developer's project.
  const agentPrompt = [
    `Add Dari to this project.`,
    ``,
    `Dari is an OpenAI- and Anthropic-compatible model gateway that seamlessly integrates with user subscriptions. A user clicks Connect with Dari, connects their own AI subscription or API key, and this app calls models on it.`,
    ``,
    `- Gateway URL: ${ROUTING_URL}`,
    `- Client: npm install @mupt-ai/dari-gateway, imported from "@mupt-ai/dari-gateway/link/client"`,
    app
      ? `- Client id: ${app.client_id}`
      : `- Client id: ask me for it. I register the app at ${window.location.origin}/apps.`,
    ...(app?.confidential
      ? [`- Client secret: read it from the environment and never hard-code it. Ask me for it.`]
      : []),
    `- Model calls: the user's token is the API key for ${baseUrl}, with any model from GET ${baseUrl}/models.`,
    `- Keep it small: ${smallest}. Make every Dari call with the client. Dari refuses a model the user did not share, a plan at its limit, and a disconnected user on each request, so show its errors instead of checking first.`,
    `- Follow ${DOCS}/link/quickstart.md. Every docs page is listed at ${DOCS}/llms.txt.`,
  ].join("\n");
  const button = [
    `import { DariLink } from "@mupt-ai/dari-gateway/link/client";`,
    ``,
    `DariLink.renderButton(document.getElementById("connect-dari"), {`,
    `  onClick: async () => {`,
    `    const { code, codeVerifier } = await DariLink.open({`,
    `      gatewayUrl: "${ROUTING_URL}",`,
    `      clientId: "${app?.client_id ?? "lnk_…"}",`,
    `      redirectUri: "https://myapp.com/dari/callback",`,
    `    });`,
    app && !app.confidential
      ? `    // Exchange code and codeVerifier for the user's tokens.`
      : `    // Send code and codeVerifier to your server to exchange for the refresh token.`,
    `  },`,
    `});`,
  ].join("\n");
  const request = [
    `curl ${baseUrl}/chat/completions \\`,
    `  -H "Authorization: Bearer $USER_ACCESS_TOKEN" \\`,
    `  -H "Content-Type: application/json" \\`,
    `  -d '{"model": "claude-sonnet-5-5", "messages": [{"role": "user", "content": "Hi"}]}'`,
  ].join("\n");

  return (
    <div className="px-6 py-6">
      <h1 className="mb-6 text-xl font-medium">Overview</h1>
      <div className="flex flex-col gap-4">
        <section className="border border-border bg-card">
          <div className="flex min-h-14 items-center px-4 py-3">
            <h2 className="flex items-center gap-1.5 text-sm font-medium">
              Set Up With A Coding Agent
              <HelpTooltip label="About Set Up With A Coding Agent">
                Paste this into Claude Code, Codex, Cursor, or another coding
                agent running in your project.
              </HelpTooltip>
            </h2>
          </div>
          <div className="border-t border-border p-4">
            <CodeBlock code={agentPrompt} label="Agent Prompt" wrap />
          </div>
        </section>
        <Step
          number={1}
          title="Register Your App"
          help="Registering gives the client id your Connect with Dari button uses. The prompt and the button below fill it in."
          action={
            <Button asChild size="sm">
              <Link to="/apps">{app ? "Apps" : "Register App"}</Link>
            </Button>
          }
        />
        <Step number={2} title="Add The Button">
          <CodeBlock code={button} label="Connect With Dari Button" />
        </Step>
        <Step
          number={3}
          title="Call Any Model"
          help="The token from a connection works like an OpenAI or Anthropic API key, and runs on what that user connected."
        >
          <CodeBlock code={request} label="Request" />
        </Step>
        <section className="border border-border bg-card">
          <h2 className="px-4 py-3 text-sm font-medium">Documentation</h2>
          <ul className="divide-y divide-border border-t border-border">
            {REFERENCES.map((reference) => (
              <li key={reference.href}>
                <a
                  href={reference.href}
                  target="_blank"
                  rel="noreferrer noopener"
                  className="group flex min-h-11 items-center justify-between gap-4 px-4 text-sm text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
                >
                  {reference.label}
                  <ArrowUpRight
                    className="size-4 text-faint group-hover:text-foreground"
                    aria-hidden="true"
                  />
                </a>
              </li>
            ))}
          </ul>
        </section>
      </div>
    </div>
  );
}

function Step({
  number,
  title,
  help,
  action,
  children,
}: {
  number: number;
  title: string;
  help?: string;
  action?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <section className="border border-border bg-card">
      <div className="flex min-h-14 items-center justify-between gap-4 px-4 py-3">
        <h2 className="flex items-center gap-3 text-sm font-medium">
          <span className="inline-flex size-5 items-center justify-center rounded-sm bg-foreground/[0.07] text-xs tabular-nums text-muted-foreground">
            {number}
          </span>
          {title}
          {help ? (
            <HelpTooltip label={`About ${title}`}>{help}</HelpTooltip>
          ) : null}
        </h2>
        {action}
      </div>
      {children ? (
        <div className="flex flex-col gap-4 border-t border-border p-4">
          {children}
        </div>
      ) : null}
    </section>
  );
}

function CodeBlock({
  code,
  label,
  wrap = false,
}: {
  code: string;
  label: string;
  // For prose, which wraps; code scrolls sideways instead.
  wrap?: boolean;
}) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="relative">
      <pre
        className={cn(
          "rounded-lg border border-border bg-foreground/[0.03] py-3 pl-3.5 pr-12 font-mono text-xs leading-5 text-foreground",
          wrap ? "whitespace-pre-wrap break-words" : "overflow-x-auto",
        )}
      >
        {code}
      </pre>
      <button
        type="button"
        aria-label={`Copy ${label}`}
        onClick={async () => {
          if (await copyTextToClipboard(code)) {
            setCopied(true);
            window.setTimeout(() => setCopied(false), 2000);
          }
        }}
        className="absolute right-1.5 top-1.5 inline-flex size-8 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
      >
        {copied ? (
          <Check className="size-4 text-brand" aria-hidden="true" />
        ) : (
          <Copy className="size-4" aria-hidden="true" />
        )}
        <span role="status" className="sr-only">
          {copied ? "Copied To Clipboard" : ""}
        </span>
      </button>
    </div>
  );
}
