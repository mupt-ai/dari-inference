import { useEffect, useState } from "react";
import { Link, useOutletContext, useParams } from "react-router-dom";
import { ArrowLeft } from "lucide-react";

import { apiFetch } from "@/lib/api";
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
    <div className="px-6 py-6">
      <Link
        to="/agents"
        className="mb-4 inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="h-4 w-4" />
        Agents
      </Link>

      <div className="mb-6">
        <h1 className="text-xl font-medium">{data?.agent.name ?? "Agent"}</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Sessions for this agent.
        </p>
      </div>

      {error && (
        <div className="mb-6 border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {error}
        </div>
      )}

      {data === null && !error ? (
        <div className="text-sm text-muted-foreground">loading…</div>
      ) : data && data.sessions.length === 0 ? (
        <div className="border border-border bg-card p-6 text-sm text-muted-foreground">
          No sessions yet.
        </div>
      ) : (
        <div className="border border-border">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-border bg-muted/40 text-left text-xs uppercase tracking-widest text-muted-foreground">
                <th className="px-4 py-2 font-medium">Session ID</th>
                <th className="px-4 py-2 font-medium">Messages</th>
              </tr>
            </thead>
            <tbody>
              {data?.sessions.map((session) => (
                <tr
                  key={session.id}
                  className="border-b border-border last:border-b-0"
                >
                  <td className="px-4 py-2 font-mono text-xs text-foreground">
                    {session.id}
                  </td>
                  <td className="px-4 py-2 tabular-nums text-foreground">
                    {session.message_count}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
