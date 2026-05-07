import { useMemo, useState } from "react";
import { Check, Copy } from "lucide-react";

import { Button } from "@/components/ui/button";
import { API_URL } from "@/lib/env";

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

export function SessionQuickStart(props: SessionQuickStartProps) {
  const apiBaseUrl = getDisplayApiUrl();
  const cliApiUrlFlag = apiBaseUrl === DEFAULT_API_URL ? "" : ` --api-url ${shellArg(apiBaseUrl)}`;

  const snippets = useMemo(() => {
    if (props.mode === "create") {
      return {
        title: "Start your first session",
        description:
          "Create a durable session from this agent's active version. Then open it here to send messages and watch events.",
        cli: `dari session create --agent ${shellArg(props.agentId)}${cliApiUrlFlag}`,
        curl: `curl -X POST ${apiBaseUrl}/v1/agents/${encodeURIComponent(props.agentId)}/sessions \\\n  -H "Authorization: Bearer $DARI_API_KEY"`,
      };
    }

    return {
      title: "Send the first message",
      description:
        "This session is ready. Send a user message to kick off the agent run; the timeline will update as events arrive.",
      cli: `dari session send ${shellArg(props.sessionId)} ${shellArg(SAMPLE_MESSAGE)}${cliApiUrlFlag}`,
      curl: `curl -X POST ${apiBaseUrl}/v1/sessions/${encodeURIComponent(props.sessionId)}/events \\\n  -H "Authorization: Bearer $DARI_API_KEY" \\\n  -H "Content-Type: application/json" \\\n  -d '{
    "type": "user.message",
    "content": [{ "type": "text", "text": "${SAMPLE_MESSAGE}" }]
  }'`,
    };
  }, [apiBaseUrl, cliApiUrlFlag, props]);

  return (
    <div className="border border-border bg-card p-6">
      <div className="space-y-1">
        <h3 className="text-sm font-medium text-foreground">{snippets.title}</h3>
        <p className="max-w-2xl text-sm text-muted-foreground">
          {snippets.description}
        </p>
      </div>

      <div className="mt-4 grid gap-3 lg:grid-cols-2">
        <CommandSnippet
          label="CLI"
          helper="Run `dari auth login` once, then:"
          value={snippets.cli}
        />
        <CommandSnippet
          label="cURL"
          helper="Set DARI_API_KEY to an API key, then:"
          value={snippets.curl}
        />
      </div>
    </div>
  );
}

function CommandSnippet({
  label,
  helper,
  value,
}: {
  label: string;
  helper: string;
  value: string;
}) {
  const [copyState, setCopyState] = useState<"idle" | "copied" | "failed">("idle");

  const handleCopy = async () => {
    const copied = await copyText(value);
    setCopyState(copied ? "copied" : "failed");
    setTimeout(() => setCopyState("idle"), 2000);
  };

  return (
    <div className="flex min-w-0 flex-col border border-border bg-muted/20">
      <div className="flex items-start justify-between gap-3 border-b border-border px-3 py-2">
        <div className="min-w-0 space-y-0.5">
          <div className="text-xs uppercase tracking-widest text-muted-foreground">
            {label}
          </div>
          <div className="text-xs text-muted-foreground">{helper}</div>
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={handleCopy}
          className="h-7 shrink-0 gap-1.5 px-2"
        >
          {copyState === "copied" ? (
            <Check className="h-3.5 w-3.5" />
          ) : (
            <Copy className="h-3.5 w-3.5" />
          )}
          {copyState === "copied" ? "Copied" : copyState === "failed" ? "Select text" : "Copy"}
        </Button>
      </div>
      <pre className="min-h-24 overflow-x-auto whitespace-pre-wrap break-words p-3 font-mono text-xs leading-5 text-foreground">
        {value}
      </pre>
    </div>
  );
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
  if (API_URL.startsWith("http://") || API_URL.startsWith("https://")) {
    return API_URL;
  }
  return DEFAULT_API_URL;
}

function shellArg(value: string): string {
  if (/^[A-Za-z0-9_./:@=-]+$/.test(value)) return value;
  return `'${value.replaceAll("'", "'\\''")}'`;
}
