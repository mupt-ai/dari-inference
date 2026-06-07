import { ReactNode, useMemo, useState } from "react";
import { Check, Copy } from "lucide-react";

import { Button } from "@/components/ui/button";
import { API_URL } from "@/lib/env";
import { cn } from "@/lib/utils";

const DEFAULT_API_URL = "https://api.dari.dev";
const SAMPLE_MESSAGE = "Hello from Dari";

type SessionQuickStartProps =
  | {
      mode: "create";
      agentId: string;
    }
  | {
      mode: "message";
      agentId: string;
      sessionId: string;
    };

type Snippet = {
  key: "cli" | "curl";
  label: string;
  helper: string;
  value: string;
};

export function SessionQuickStart(props: SessionQuickStartProps) {
  const apiBaseUrl = getDisplayApiUrl();
  const cliApiUrlFlag =
    apiBaseUrl === DEFAULT_API_URL ? "" : ` --api-url ${shellArg(apiBaseUrl)}`;

  const snippets = useMemo<Snippet[]>(() => {
    if (props.mode === "create") {
      return [
        {
          key: "cli",
          label: "CLI",
          helper: "Run `dari auth login` once first. Creates a new session automatically.",
          value: `dari session send --agent ${shellArg(props.agentId)} ${shellArg(SAMPLE_MESSAGE)}${cliApiUrlFlag}`,
        },
        {
          key: "curl",
          label: "cURL",
          helper: "Set `DARI_API_KEY` to an API key. Creates a new session automatically.",
          value: `curl -X POST ${apiBaseUrl}/v1/agents/${encodeURIComponent(props.agentId)}/messages \\\n  -H "Authorization: Bearer $DARI_API_KEY" \\\n  -H "Content-Type: application/json" \\\n  -d '{
    "type": "user.message",
    "content": [{ "type": "text", "text": "${SAMPLE_MESSAGE}" }]
  }'`,
        },
      ];
    }

    return [
      {
        key: "cli",
        label: "CLI",
        helper: "Run `dari auth login` once first.",
        value: `dari session send ${shellArg(props.sessionId)} ${shellArg(SAMPLE_MESSAGE)}${cliApiUrlFlag}`,
      },
      {
        key: "curl",
        label: "cURL",
        helper: "Set `DARI_API_KEY` to an API key.",
        value: `curl -X POST ${apiBaseUrl}/v1/sessions/${encodeURIComponent(props.sessionId)}/events \\\n  -H "Authorization: Bearer $DARI_API_KEY" \\\n  -H "Content-Type: application/json" \\\n  -d '{
    "type": "user.message",
    "content": [{ "type": "text", "text": "${SAMPLE_MESSAGE}" }]
  }'`,
      },
    ];
  }, [apiBaseUrl, cliApiUrlFlag, props]);

  return <TabbedSnippet snippets={snippets} />;
}

function TabbedSnippet({ snippets }: { snippets: Snippet[] }) {
  const [activeKey, setActiveKey] = useState<Snippet["key"]>(snippets[0].key);
  const active = snippets.find((s) => s.key === activeKey) ?? snippets[0];

  const [copyState, setCopyState] = useState<"idle" | "copied" | "failed">("idle");

  const handleCopy = async () => {
    const copied = await copyText(active.value);
    setCopyState(copied ? "copied" : "failed");
    setTimeout(() => setCopyState("idle"), 2000);
  };

  return (
    <div className="border border-border bg-card">
      <div className="flex items-center justify-between gap-2 border-b border-border pl-3 pr-2">
        <div className="flex">
          {snippets.map((snippet) => {
            const isActive = snippet.key === activeKey;
            return (
              <button
                key={snippet.key}
                type="button"
                onClick={() => setActiveKey(snippet.key)}
                className={cn(
                  "-mb-px border-b-2 px-3 py-2.5 text-xs uppercase tracking-widest transition-colors",
                  isActive
                    ? "border-brand text-foreground"
                    : "border-transparent text-muted-foreground hover:text-foreground"
                )}
              >
                {snippet.label}
              </button>
            );
          })}
        </div>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={handleCopy}
          className="h-7 shrink-0 gap-1.5 px-2"
        >
          {copyState === "copied" ? (
            <Check className="h-3.5 w-3.5" />
          ) : (
            <Copy className="h-3.5 w-3.5" />
          )}
          {copyState === "copied"
            ? "Copied"
            : copyState === "failed"
              ? "Select Text"
              : "Copy"}
        </Button>
      </div>

      <pre className="overflow-x-auto whitespace-pre-wrap break-words p-4 font-mono text-xs leading-5 text-foreground">
        {active.value}
      </pre>

      {active.helper && (
        <div className="border-t border-border px-4 py-2 text-xs text-muted-foreground">
          {renderInlineCode(active.helper)}
        </div>
      )}
    </div>
  );
}

function renderInlineCode(text: string): ReactNode {
  const parts = text.split(/(`[^`]+`)/g);
  return parts.map((part, i) => {
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      return (
        <code
          key={i}
          className="rounded bg-muted/60 px-1 py-0.5 font-mono text-[0.95em] text-foreground"
        >
          {part.slice(1, -1)}
        </code>
      );
    }
    return <span key={i}>{part}</span>;
  });
}

async function copyText(value: string): Promise<boolean> {
  try {
    if (window.isSecureContext && navigator.clipboard) {
      await navigator.clipboard.writeText(value);
      return true;
    }
  } catch {
    // Fall back for browsers that expose clipboard but reject this origin.
  }

  const textarea = document.createElement("textarea");
  textarea.value = value;
  textarea.setAttribute("readonly", "");
  textarea.style.position = "fixed";
  textarea.style.left = "0";
  textarea.style.top = "0";
  textarea.style.opacity = "0";
  textarea.style.pointerEvents = "none";

  document.body.appendChild(textarea);
  textarea.focus();
  textarea.select();

  try {
    return document.execCommand("copy");
  } catch {
    return false;
  } finally {
    document.body.removeChild(textarea);
  }
}

function getDisplayApiUrl(): string {
  const fallbackUrl =
    typeof window !== "undefined" && window.location.origin
      ? window.location.origin.replace(/\/+$/, "")
      : DEFAULT_API_URL;
  try {
    const { protocol } = new URL(API_URL);
    return protocol === "http:" || protocol === "https:" ? API_URL : fallbackUrl;
  } catch {
    return fallbackUrl;
  }
}

function shellArg(value: string): string {
  if (/^[A-Za-z0-9_./:@=-]+$/.test(value)) return value;
  return `'${value.replaceAll("'", "'\\''")}'`;
}
