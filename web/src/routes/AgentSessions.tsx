import { useEffect, useState } from "react";
import { Link, useOutletContext, useParams } from "react-router-dom";
import { ChevronRight } from "lucide-react";

import { SessionQuickStart } from "@/components/SessionQuickStart";
import { apiFetch } from "@/lib/api";
import { AgentLayout } from "@/routes/AgentLayout";
import type { AppContext } from "@/routes/AppLayout";

type Agent = {
  id: string;
  name: string;
  active_version_id: string | null;
  created_at: string;
  deleted_at: string | null;
};

type AgentSessionSummary = {
  id: string;
  message_count: number;
};

type AgentSessionsResponse = {
  agent: Agent;
  sessions: AgentSessionSummary[];
};

export default function AgentSessions() {
  const ctx = useOutletContext<AppContext>();
  const { agentId } = useParams<{ agentId: string }>();
  const [data, setData] = useState<AgentSessionsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!agentId) return;
    let cancelled = false;
    setData(null);
    setError(null);

    apiFetch<AgentSessionsResponse>(
      `/v1/organizations/${ctx.currentOrg.id}/agents/${agentId}/sessions`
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
  }, [ctx.currentOrg.id, agentId]);

  return (
    <AgentLayout activeTab="sessions" agent={data?.agent ?? null}>
      {error && (
        <div className="mb-6 border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {error}
        </div>
      )}

      {data === null && !error ? (
        <div className="text-sm text-muted-foreground">loading…</div>
      ) : data && data.sessions.length === 0 && agentId ? (
        <SessionQuickStart mode="create" agentId={agentId} />
      ) : (
        <div className="divide-y divide-border border border-border bg-card">
          {data?.sessions.map((session) => (
            <Link
              key={session.id}
              to={`/agents/${agentId}/sessions/${session.id}`}
              className="group flex items-center justify-between gap-4 px-4 py-3 transition-colors hover:bg-muted/40 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
            >
              <div className="flex min-w-0 flex-col gap-0.5">
                <code className="truncate font-mono text-sm text-foreground">
                  {session.id}
                </code>
                <span className="text-xs text-muted-foreground">
                  {session.message_count}{" "}
                  {session.message_count === 1 ? "message" : "messages"}
                </span>
              </div>
              <ChevronRight className="h-4 w-4 shrink-0 text-muted-foreground transition-colors group-hover:text-foreground" />
            </Link>
          ))}
        </div>
      )}
    </AgentLayout>
  );
}
