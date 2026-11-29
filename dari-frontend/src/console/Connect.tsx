import { useState } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { ArrowUpRight, X } from "lucide-react";

import { TabButton } from "@/components/TabButton";
import {
  DIALOG_CONTENT_CLASS,
  DIALOG_OVERLAY_CLASS,
} from "@/components/ui/dialog-classes";
import { CodeBlock, Panel } from "@/console/parts";
import {
  SERVER_LANGUAGES,
  serverSnippet,
  type ServerLanguage,
} from "@/console/serverSnippets";
import { ROUTING_URL } from "@/lib/env";
import type { LinkRegisteredApp } from "@/lib/link";
import { cn } from "@/lib/utils";

const DOCS = "https://docs.dari.dev";

// What the app's environment holds. The secret is known only right after it
// is made; otherwise its line says where to get one.
export function envBlock(project: LinkRegisteredApp, secret?: string | null): string {
  return [
    `DARI_GATEWAY_URL=${ROUTING_URL}`,
    `DARI_CLIENT_ID=${project.client_id}`,
    ...(project.confidential
      ? secret
        ? [`DARI_CLIENT_SECRET=${secret}`]
        : [
            `# Server only. Shown once when the project was made; rotate it in Settings.`,
            `DARI_CLIENT_SECRET=`,
          ]
      : []),
  ].join("\n");
}

// What a coding agent needs to add Connect with Dari. Every value it needs
// comes from the environment, so the prompt holds nothing to keep secret or
// keep in sync.
function agentPrompt(project: LinkRegisteredApp): string {
  const keep = project.confidential
    ? "the button, an endpoint that makes the user's link token, an endpoint that exchanges the code, and the refresh token stored per user"
    : "the button, the code exchange, and the token set kept in the app's storage and given to the client as loadTokens and saveTokens";
  return [
    `Add Connect with Dari to this project.`,
    ``,
    `Dari is an OpenAI- and Anthropic-compatible model gateway. A user clicks Connect with Dari, connects their own AI subscription or API key, and this app calls models on it.`,
    ``,
    project.confidential
      ? `- Configuration: read DARI_GATEWAY_URL, DARI_CLIENT_ID, and DARI_CLIENT_SECRET from the server's environment. The secret never reaches the browser. Never hard-code them; if they are not set, ask me for them.`
      : `- Configuration: DARI_GATEWAY_URL and DARI_CLIENT_ID come from the environment, exposed to the client the way this project exposes public settings. There is no client secret. Never hard-code them; if they are not set, ask me for them.`,
    project.confidential
      ? `- Client: the button is always JavaScript: npm install @mupt-ai/dari-gateway, imported from "@mupt-ai/dari-gateway/link/client". A JavaScript or TypeScript server uses the same client; a server in any other language calls the HTTP endpoints directly (${DOCS}/link/reference/http.md) with its usual HTTP library, adding no Dari SDK.`
      : `- Client: npm install @mupt-ai/dari-gateway, imported from "@mupt-ai/dari-gateway/link/client".`,
    `- Model calls: the user's access token is the API key for $DARI_GATEWAY_URL/v1, with any model from GET $DARI_GATEWAY_URL/v1/models.`,
    `- Keep it small: ${keep}. Dari refuses a model the user did not share, a plan at its limit, and a disconnected user on each request, so show its errors instead of checking first.`,
    `- Follow ${DOCS}/link/quickstart.md. Every docs page is listed at ${DOCS}/llms.txt.`,
  ].join("\n");
}

// The browser half of a Server project, whatever its server is written in.
function browserSnippet(): string {
  return [
    `import { DariLink } from "@mupt-ai/dari-gateway/link/client";`,
    ``,
    `DariLink.renderButton(document.getElementById("connect-dari"), {`,
    `  onClick: async () => {`,
    `    const { code } = await DariLink.open(async () => ({`,
    `      gatewayUrl: "${ROUTING_URL}",`,
    `      linkToken: (await (await fetch("/api/dari/link-token", { method: "POST" })).json()).linkToken,`,
    `    }));`,
    `    await fetch("/api/dari/connect", {`,
    `      method: "POST",`,
    `      headers: { "content-type": "application/json" },`,
    `      body: JSON.stringify({ code }),`,
    `    });`,
    `  },`,
    `});`,
  ].join("\n");
}

function publicSnippets(project: LinkRegisteredApp): { label: string; code: string }[] {
  return [
    {
      label: "Connect",
      code: [
        `import { DariLink, exchange } from "@mupt-ai/dari-gateway/link/client";`,
        ``,
        `const dari = { gatewayUrl: "${ROUTING_URL}", clientId: "${project.client_id}" };`,
        `const redirectUri = "${project.redirect_uris[0] ?? "https://myapp.com/dari/callback"}";`,
        ``,
        `DariLink.renderButton(document.getElementById("connect-dari"), {`,
        `  onClick: async () => {`,
        `    const { code, codeVerifier } = await DariLink.open({ ...dari, redirectUri });`,
        `    const tokens = await exchange({ ...dari, code, codeVerifier, redirectUri });`,
        `    localStorage.setItem("dari", JSON.stringify(tokens));`,
        `  },`,
        `});`,
      ].join("\n"),
    },
    {
      label: "Model Call",
      code: [
        `import { linkFetch } from "@mupt-ai/dari-gateway/link/client";`,
        ``,
        `// The refresh token rotates on every use, so the client keeps the token set.`,
        `const fetchDari = linkFetch({`,
        `  ...dari,`,
        `  loadTokens: async () => JSON.parse(localStorage.getItem("dari")),`,
        `  saveTokens: async (tokens) => localStorage.setItem("dari", JSON.stringify(tokens)),`,
        `});`,
        ``,
        `const response = await fetchDari("/v1/chat/completions", {`,
        `  method: "POST",`,
        `  headers: { "content-type": "application/json" },`,
        `  body: JSON.stringify({ model: "dari/routing", messages: [{ role: "user", content: "Hi" }] }),`,
        `});`,
      ].join("\n"),
    },
  ];
}

type Tab = "agent" | "manual";

// How to connect an app to this project: its environment, then a prompt for
// a coding agent or the code to write by hand, its server in any language.
export function ConnectGuide({ project }: { project: LinkRegisteredApp }) {
  const [tab, setTab] = useState<Tab>("agent");
  const [language, setLanguage] = useState<ServerLanguage>("node");
  return (
    <div className="flex flex-col gap-4">
      <Panel
        title="Environment"
        help={
          project.confidential
            ? "Set these where your server runs. The client secret stays on the server."
            : "Set these where your app reads its public settings. A Browser Or Native project has no secret."
        }
      >
        <div className="p-4">
          <CodeBlock code={envBlock(project)} label="Environment" />
        </div>
      </Panel>
      <section className="border border-border bg-card">
        <div className="flex items-end justify-between gap-4 border-b border-border px-4 pt-3">
          <div className="flex gap-5 whitespace-nowrap">
            <TabButton active={tab === "agent"} onClick={() => setTab("agent")}>
              Coding Agent
            </TabButton>
            <TabButton active={tab === "manual"} onClick={() => setTab("manual")}>
              Manual
            </TabButton>
          </div>
          <a
            href={`${DOCS}/link/quickstart`}
            target="_blank"
            rel="noreferrer noopener"
            className="mb-2 inline-flex items-center gap-1 text-[13px] text-muted-foreground hover:text-foreground"
          >
            Quickstart
            <ArrowUpRight className="size-3.5" aria-hidden="true" />
          </a>
        </div>
        <div className="flex flex-col gap-4 p-4">
          {tab === "agent" ? (
            <CodeBlock code={agentPrompt(project)} label="Agent Prompt" wrap />
          ) : project.confidential ? (
            <>
              <div className="space-y-1.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-xs text-faint">Server</span>
                  <div className="max-w-full overflow-x-auto">
                    <div
                      role="group"
                      aria-label="Server Language"
                      className="inline-flex divide-x divide-border overflow-hidden rounded-md border border-input text-[13px]"
                    >
                      {SERVER_LANGUAGES.map((option) => (
                        <button
                          key={option.value}
                          type="button"
                          aria-pressed={language === option.value}
                          onClick={() => setLanguage(option.value)}
                          className={cn(
                            "whitespace-nowrap px-2.5 py-1 transition-colors",
                            language === option.value
                              ? "bg-foreground/15 text-foreground"
                              : "text-muted-foreground hover:bg-accent hover:text-foreground",
                          )}
                        >
                          {option.label}
                        </button>
                      ))}
                    </div>
                  </div>
                </div>
                <CodeBlock code={serverSnippet(language)} label="Server" />
              </div>
              <div className="space-y-1.5">
                <span className="text-xs text-faint">Browser</span>
                <CodeBlock code={browserSnippet()} label="Browser" />
              </div>
            </>
          ) : (
            publicSnippets(project).map((snippet) => (
              <div key={snippet.label} className="space-y-1.5">
                <span className="text-xs text-faint">{snippet.label}</span>
                <CodeBlock code={snippet.code} label={snippet.label} />
              </div>
            ))
          )}
        </div>
      </section>
    </div>
  );
}

export function ConnectDialog({
  project,
  open,
  onOpenChange,
}: {
  project: LinkRegisteredApp;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className={DIALOG_OVERLAY_CLASS} />
        <DialogPrimitive.Content
          aria-describedby={undefined}
          onOpenAutoFocus={(event) => {
            event.preventDefault();
            (event.currentTarget as HTMLElement).focus();
          }}
          className={cn(
            DIALOG_CONTENT_CLASS,
            "max-h-[calc(100svh-4rem)] max-w-3xl overflow-y-auto p-4 sm:p-6",
          )}
        >
          <div className="mb-4 flex items-center justify-between gap-4">
            <DialogPrimitive.Title className="text-base font-medium">
              Connect {project.name}
            </DialogPrimitive.Title>
            <DialogPrimitive.Close asChild>
              <button
                type="button"
                aria-label="Close"
                className="-my-1 -mr-2 inline-flex size-8 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                <X className="size-4" aria-hidden="true" />
              </button>
            </DialogPrimitive.Close>
          </div>
          <ConnectGuide project={project} />
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}
