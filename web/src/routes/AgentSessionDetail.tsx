import { useEffect, useState } from "react";
import { Link, useOutletContext, useParams } from "react-router-dom";
import {
  AlertCircle,
  ArrowLeft,
  ChevronDown,
  ChevronRight,
  Wrench,
} from "lucide-react";

import { apiFetch } from "@/lib/api";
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
  system_prompt: string | null;
  transcript: Turn[];
};

type MessagePart = Record<string, unknown> & { type?: string };
type AssistantContentBlock = Record<string, unknown> & { type?: string };

type Turn = {
  type: "turn";
  id: string;
  message_id: string;
  user_created_at: string;
  user_content: MessagePart[];
  assistant_created_at: string | null;
  assistant_status: "queued" | "running" | "completed" | "failed";
  assistant_content: AssistantContentBlock[];
  error_message: string | null;
};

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

    apiFetch<SessionDetailResponse>(
      `/v1/organizations/${ctx.currentOrg.id}/agents/${agentId}/sessions/${sessionId}`
    )
      .then((resp) => {
        if (!cancelled) setData(resp);
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      });

    return () => {
      cancelled = true;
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
        <SessionView data={data} turns={data.transcript} />
      ) : null}
    </div>
  );
}

function SessionView({ data, turns }: { data: SessionDetailResponse; turns: Turn[] }) {
  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-medium">{data.agent.name}</h1>
        <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
          <span>
            session <code className="font-mono text-foreground">{data.session.id}</code>
          </span>
          <span className="text-muted-foreground/50">·</span>
          <span>status {data.session.status}</span>
          <span className="text-muted-foreground/50">·</span>
          <span>{formatDateTime(data.session.created_at)}</span>
        </div>
      </div>

      {data.system_prompt && <SystemPromptCard prompt={data.system_prompt} />}

      {turns.length === 0 ? (
        <div className="border border-border bg-card p-6 text-sm text-muted-foreground">
          No messages in this session yet.
        </div>
      ) : (
        <div className="space-y-3">
          {turns.map((turn) => (
            <MessageCard key={turn.id} turn={turn} />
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

function MessageCard({ turn }: { turn: Turn }) {
  return (
    <div className="space-y-2">
      <UserMessage parts={turn.user_content} createdAt={turn.user_created_at} />
      <AssistantOutput turn={turn} />
    </div>
  );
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

function AssistantOutput({ turn }: { turn: Turn }) {
  const blocks = turn.assistant_content;
  const completedAt = turn.assistant_created_at ?? turn.user_created_at;

  if (blocks.length === 0 && turn.error_message === null && turn.assistant_status !== "completed") {
    return (
      <div className="border border-border bg-card">
        <div className="flex items-center justify-between border-b border-border bg-muted/30 px-4 py-2">
          <span className="text-xs uppercase tracking-widest text-muted-foreground">Assistant</span>
          <span className="text-xs text-muted-foreground">{turn.assistant_status}</span>
        </div>
        <div className="px-4 py-3 text-sm text-muted-foreground">
          {turn.assistant_status === "running" ? "responding…" : turn.assistant_status}
        </div>
      </div>
    );
  }

  return (
    <div className="border border-border bg-card">
      <div className="flex items-center justify-between border-b border-border bg-muted/30 px-4 py-2">
        <span className="text-xs uppercase tracking-widest text-muted-foreground">Assistant</span>
        <span className="text-xs text-muted-foreground">
          {turn.assistant_status} · {formatDateTime(completedAt)}
        </span>
      </div>
      <div className="space-y-3 px-4 py-3">
        {blocks.map((block, i) => (
          <AssistantBlock key={i} block={block} />
        ))}
        {turn.error_message !== null && (
          <div className="border border-destructive/50 bg-destructive/10 p-3 text-sm">
            <div className="mb-1 text-xs uppercase tracking-widest text-destructive-foreground">error</div>
            <JsonBlock value={turn.error_message} />
          </div>
        )}
        {blocks.length === 0 && turn.error_message === null && (
          <div className="text-sm text-muted-foreground">(no assistant output)</div>
        )}
      </div>
    </div>
  );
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
  if (block.type === "toolCall" || block.type === "tool_call") {
    const name =
      typeof block.name === "string"
        ? block.name
        : typeof block.toolName === "string"
          ? block.toolName
          : "tool";
    const args = block.arguments ?? block.input ?? {};
    const result = Array.isArray(block.result) ? block.result : null;
    const isError = Boolean(block.is_error ?? block.isError);
    return (
      <ToolBlock name={name} isError={isError}>
        <ToolSection label="Arguments">
          <JsonBlock value={args} />
        </ToolSection>
        {result && (
          <ToolSection label="Result">
            <ToolResultContent value={result} />
          </ToolSection>
        )}
      </ToolBlock>
    );
  }
  if (block.type === "toolResult" || block.type === "tool_result") {
    const name =
      typeof block.tool_name === "string"
        ? block.tool_name
        : typeof block.toolName === "string"
          ? block.toolName
          : "tool";
    const isError = Boolean(block.is_error ?? block.isError);
    const content = Array.isArray(block.content) ? block.content : [];
    return (
      <ToolBlock name={name} isError={isError}>
        <ToolResultContent value={content.length > 0 ? content : block} />
      </ToolBlock>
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
      {open && (
        <div className="space-y-3 border-t border-border px-3 py-2">
          {children}
        </div>
      )}
    </div>
  );
}

function ToolSection({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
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
          <div
            key={i}
            className="whitespace-pre-wrap font-mono text-xs text-foreground"
          >
            {text}
          </div>
        ))}
      </div>
    );
  }
  return <JsonBlock value={value} />;
}

function CollapsibleBlock({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div className="border border-border">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs text-muted-foreground hover:bg-muted/40"
      >
        {open ? (
          <ChevronDown className="h-3.5 w-3.5" />
        ) : (
          <ChevronRight className="h-3.5 w-3.5" />
        )}
        <span>{label}</span>
      </button>
      {open && (
        <div className="border-t border-border px-3 py-2">{children}</div>
      )}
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
