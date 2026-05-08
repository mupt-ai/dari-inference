import { useEffect, useState } from "react";
import { Link, useOutletContext, useParams } from "react-router-dom";
import {
  AlertCircle,
  ArrowLeft,
  ChevronDown,
  ChevronRight,
  Wrench,
} from "lucide-react";

import { SessionQuickStart } from "@/components/SessionQuickStart";
import { apiFetch, currentAccessToken } from "@/lib/api";
import { API_URL } from "@/lib/env";
import type { AppContext } from "@/routes/AppLayout";

type Agent = {
  id: string;
  name: string;
  active_version_id: string | null;
  created_at: string;
  deleted_at: string | null;
};

type SessionRecord = {
  id: string;
  agent_id: string;
  version_id: string;
  storage_binding_id: string | null;
  status: string;
  last_message_id: string | null;
  last_message_status: string | null;
  created_at: string;
};

type SessionDetailResponse = {
  agent: Agent;
  session: SessionRecord;
  cost_summary: {
    token_cost_usd: string;
    sandbox_cost_usd: string;
    total_cost_usd: string;
  };
  system_prompt: string | null;
  timeline: { items: TimelineItem[] };
};

type MessagePart = Record<string, unknown> & { type?: string };
type AssistantContentBlock = Record<string, unknown> & { type?: string };

type UserMessageItem = {
  type: "user_message";
  id: string;
  message_id: string;
  content: MessagePart[];
  created_at: string;
};

type AssistantMessageItem = {
  type: "assistant_message";
  id: string;
  message_id: string;
  status: "queued" | "running" | "waiting_for_tool" | "completed" | "failed";
  content: AssistantContentBlock[];
  created_at: string;
  error_message: string | null;
};

type ToolCallItem = {
  type: "tool_call";
  id: string;
  message_id: string;
  tool_call_id: string;
  tool_name: string;
  arguments: unknown;
  status: "requested" | "running" | "completed" | "failed";
  result: unknown;
  is_error: boolean;
  created_at: string;
  completed_at: string | null;
};

type TimelineItem = UserMessageItem | AssistantMessageItem | ToolCallItem;

export default function AgentSessionDetail() {
  const ctx = useOutletContext<AppContext>();
  const { agentId, sessionId } = useParams<{
    agentId: string;
    sessionId: string;
  }>();
  const [data, setData] = useState<SessionDetailResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!agentId || !sessionId) return;
    let cancelled = false;
    setData(null);
    setError(null);

    const load = () =>
      apiFetch<SessionDetailResponse>(
        `/v1/organizations/${ctx.currentOrg.id}/agents/${agentId}/sessions/${sessionId}`
      )
        .then((resp) => {
          if (!cancelled) setData(resp);
        })
        .catch((e) => {
          if (!cancelled) setError(e instanceof Error ? e.message : String(e));
        });

    void load();

    let reloadTimer: ReturnType<typeof setTimeout> | null = null;
    const scheduleReload = () => {
      if (reloadTimer) return;
      reloadTimer = setTimeout(() => {
        reloadTimer = null;
        void load();
      }, 150);
    };

    const controller = new AbortController();
    const pause = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
    let lastEventId: string | null = null;
    void (async () => {
      while (!cancelled) {
        const token = await currentAccessToken();
        const headers: Record<string, string> = { Accept: "text/event-stream" };
        if (token) headers.Authorization = `Bearer ${token}`;
        if (lastEventId) headers["Last-Event-ID"] = lastEventId;
        const resp = await fetch(
          `${API_URL}/v1/organizations/${ctx.currentOrg.id}/agents/${agentId}/sessions/${sessionId}/stream`,
          {
            headers,
            signal: controller.signal,
          }
        ).catch(() => null);
        if (!resp?.ok || !resp.body) {
          await pause(1000);
          continue;
        }
        const reader = resp.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        try {
          while (!cancelled) {
            const { done, value } = await reader.read();
            if (done) break;
            buffer += decoder.decode(value, { stream: true });
            let boundaryIndex = buffer.indexOf("\n\n");
            while (boundaryIndex !== -1) {
              const rawEvent = buffer.slice(0, boundaryIndex);
              buffer = buffer.slice(boundaryIndex + 2);
              lastEventId = parseSseEventId(rawEvent) ?? lastEventId;
              scheduleReload();
              boundaryIndex = buffer.indexOf("\n\n");
            }
          }
        } catch {
          // Ignore disconnect/abort; the initial fetch still rendered the page.
        }
        await pause(1000);
      }
    })();

    return () => {
      cancelled = true;
      if (reloadTimer) clearTimeout(reloadTimer);
      controller.abort();
    };
  }, [ctx.currentOrg.id, agentId, sessionId]);

  return (
    <div className="px-6 py-6">
      <Link
        to={`/agents/${agentId}`}
        className="mb-4 inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="h-4 w-4" />
        Sessions
      </Link>

      {error && (
        <div className="mb-6 border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {error}
        </div>
      )}

      {data === null && !error ? (
        <div className="text-sm text-muted-foreground">loading…</div>
      ) : data ? (
        <SessionView data={data} />
      ) : null}
    </div>
  );
}

function SessionView({ data }: { data: SessionDetailResponse }) {
  const items = data.timeline.items;
  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-medium">{data.agent.name}</h1>
        <div className="mt-1 space-y-1 text-xs text-muted-foreground">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span>
              session <code className="font-mono text-foreground">{data.session.id}</code>
            </span>
            <span className="text-muted-foreground/50">·</span>
            <span>status {data.session.status}</span>
            <span className="text-muted-foreground/50">·</span>
            <Link
              to={`/agents/${data.session.agent_id}/versions/${data.session.version_id}`}
              className="font-mono text-foreground hover:underline"
            >
              version {shortId(data.session.version_id)}
            </Link>
            <span className="text-muted-foreground/50">·</span>
            <span>{formatDateTime(data.session.created_at)}</span>
          </div>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span>token {formatUsd(data.cost_summary.token_cost_usd)}</span>
            <span className="text-muted-foreground/50">·</span>
            <span>sandbox {formatUsd(data.cost_summary.sandbox_cost_usd)}</span>
            <span className="text-muted-foreground/50">·</span>
            <span>total {formatUsd(data.cost_summary.total_cost_usd)}</span>
          </div>
        </div>
      </div>

      {data.system_prompt && <SystemPromptCard prompt={data.system_prompt} />}

      {items.length === 0 ? (
        <SessionQuickStart
          mode="message"
          agentId={data.session.agent_id}
          sessionId={data.session.id}
        />
      ) : (
        <div className="space-y-3">
          {items.map((item) => (
            <TimelineItemCard key={item.id} item={item} />
          ))}
        </div>
      )}
    </div>
  );
}

function SystemPromptCard({ prompt }: { prompt: string }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="border border-border bg-muted/20">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-2 px-4 py-2 text-left text-xs uppercase tracking-widest text-muted-foreground hover:bg-muted/40"
      >
        {open ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
        <span>System prompt</span>
      </button>
      {open && (
        <pre className="whitespace-pre-wrap border-t border-border bg-card px-4 py-3 font-mono text-xs text-foreground">
          {prompt}
        </pre>
      )}
    </div>
  );
}

function TimelineItemCard({ item }: { item: TimelineItem }) {
  if (item.type === "user_message") {
    return <UserMessage parts={item.content} createdAt={item.created_at} />;
  }
  if (item.type === "assistant_message") {
    return <AssistantMessage item={item} />;
  }
  return <ToolCall item={item} />;
}

function UserMessage({ parts, createdAt }: { parts: MessagePart[]; createdAt: string }) {
  return (
    <div className="border border-border bg-card">
      <div className="flex items-center justify-between border-b border-border bg-muted/30 px-4 py-2">
        <span className="text-xs uppercase tracking-widest text-muted-foreground">User</span>
        <span className="text-xs text-muted-foreground">{formatDateTime(createdAt)}</span>
      </div>
      <div className="space-y-2 px-4 py-3">
        {parts.map((part, i) => (
          <PartRenderer key={i} part={part} />
        ))}
      </div>
    </div>
  );
}

function AssistantMessage({ item }: { item: AssistantMessageItem }) {
  if (item.content.length === 0 && item.error_message === null && item.status !== "completed") {
    return (
      <div className="border border-border bg-card">
        <div className="flex items-center justify-between border-b border-border bg-muted/30 px-4 py-2">
          <span className="text-xs uppercase tracking-widest text-muted-foreground">Assistant</span>
          <span className="text-xs text-muted-foreground">{item.status}</span>
        </div>
        <div className="px-4 py-3 text-sm text-muted-foreground">
          {item.status === "running" ? "responding…" : item.status}
        </div>
      </div>
    );
  }

  return (
    <div className="border border-border bg-card">
      <div className="flex items-center justify-between border-b border-border bg-muted/30 px-4 py-2">
        <span className="text-xs uppercase tracking-widest text-muted-foreground">Assistant</span>
        <span className="text-xs text-muted-foreground">
          {item.status} · {formatDateTime(item.created_at)}
        </span>
      </div>
      <div className="space-y-3 px-4 py-3">
        {item.content.map((block, i) => (
          <AssistantBlock key={i} block={block} />
        ))}
        {item.error_message !== null && (
          <div className="border border-destructive/50 bg-destructive/10 p-3 text-sm">
            <div className="mb-1 text-xs uppercase tracking-widest text-destructive-foreground">error</div>
            <JsonBlock value={item.error_message} />
          </div>
        )}
        {item.content.length === 0 && item.error_message === null && (
          <div className="text-sm text-muted-foreground">(no assistant output)</div>
        )}
      </div>
    </div>
  );
}

function ToolCall({ item }: { item: ToolCallItem }) {
  return (
    <ToolBlock name={item.tool_name} isError={item.is_error || item.status === "failed"}>
      <ToolSection label="Status">
        <div className="font-mono text-xs text-muted-foreground">{item.status}</div>
      </ToolSection>
      <ToolSection label="Arguments">
        <JsonBlock value={item.arguments} />
      </ToolSection>
      {item.result !== null && item.result !== undefined && (
        <ToolSection label="Result">
          <ToolResultContent value={item.result} />
        </ToolSection>
      )}
    </ToolBlock>
  );
}

function PartRenderer({ part }: { part: MessagePart }) {
  if (part.type === "text" && typeof part.text === "string") {
    return <div className="whitespace-pre-wrap text-sm text-foreground">{part.text}</div>;
  }
  if (part.type === "file" && typeof part.file_id === "string") {
    return <div className="text-xs text-muted-foreground">file <code className="text-foreground">{part.file_id}</code></div>;
  }
  if (part.type === "image" && typeof part.file_id === "string") {
    return <div className="text-xs text-muted-foreground">image <code className="text-foreground">{part.file_id}</code></div>;
  }
  return <JsonBlock value={part} />;
}

function AssistantBlock({ block }: { block: AssistantContentBlock }) {
  if (block.type === "text" && typeof block.text === "string") {
    return <div className="whitespace-pre-wrap text-sm text-foreground">{block.text}</div>;
  }
  if (block.type === "thinking" && typeof block.thinking === "string") {
    return (
      <CollapsibleBlock label="Thinking">
        <pre className="whitespace-pre-wrap font-mono text-xs text-muted-foreground">{block.thinking}</pre>
      </CollapsibleBlock>
    );
  }
  return <JsonBlock value={block} />;
}

function ToolBlock({
  name,
  isError,
  children,
}: {
  name: string;
  isError: boolean;
  children: React.ReactNode;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div
      className={
        "border " +
        (isError ? "border-destructive/50 bg-destructive/10" : "border-border")
      }
    >
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-2 px-3 py-1.5 text-left hover:bg-muted/40"
      >
        {open ? (
          <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
        ) : (
          <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
        )}
        {isError ? (
          <AlertCircle className="h-3.5 w-3.5 shrink-0 text-destructive-foreground" />
        ) : (
          <Wrench className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
        )}
        <code className="truncate font-mono text-xs text-foreground">{name}</code>
        {isError && (
          <span className="ml-auto text-xs uppercase tracking-widest text-destructive-foreground">
            error
          </span>
        )}
      </button>
      {open && <div className="space-y-3 border-t border-border px-3 py-2">{children}</div>}
    </div>
  );
}

function ToolSection({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <div className="mb-1 text-xs uppercase tracking-widest text-muted-foreground">
        {label}
      </div>
      {children}
    </div>
  );
}

function ToolResultContent({ value }: { value: unknown }) {
  const arr = Array.isArray(value) ? value : null;
  const textChunks = (arr ?? [])
    .filter(
      (c): c is { type: string; text: string } =>
        typeof c === "object" &&
        c !== null &&
        (c as { type?: unknown }).type === "text" &&
        typeof (c as { text?: unknown }).text === "string"
    )
    .map((c) => c.text);
  if (textChunks.length > 0) {
    return (
      <div className="space-y-2">
        {textChunks.map((text, i) => (
          <div key={i} className="whitespace-pre-wrap font-mono text-xs text-foreground">
            {text}
          </div>
        ))}
      </div>
    );
  }
  return <JsonBlock value={value} />;
}

function CollapsibleBlock({ label, children }: { label: string; children: React.ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="border border-border">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs text-muted-foreground hover:bg-muted/40"
      >
        {open ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
        <span>{label}</span>
      </button>
      {open && <div className="border-t border-border px-3 py-2">{children}</div>}
    </div>
  );
}

function JsonBlock({ value }: { value: unknown }) {
  return <pre className="whitespace-pre-wrap break-all font-mono text-xs text-foreground">{safeStringify(value)}</pre>;
}

function safeStringify(value: unknown): string {
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

function parseSseEventId(rawEvent: string): string | null {
  for (const line of rawEvent.split("\n")) {
    if (line.startsWith("id: ")) return line.slice(4);
  }
  return null;
}

function shortId(id: string): string {
  return id.length > 16 ? id.slice(0, 16) : id;
}

function formatDateTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function formatUsd(value: string): string {
  const amount = Number(value);
  if (!Number.isFinite(amount)) return "$0.00";
  if (amount > 0 && amount < 0.01) return "<$0.01";
  return amount.toLocaleString(undefined, {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}
