import { useEffect, useState } from "react";
import { Link, useOutletContext, useParams } from "react-router-dom";
import { ChevronRight } from "lucide-react";

import { SessionQuickStart } from "@/components/SessionQuickStart";
import { Button } from "@/components/ui/button";
import { apiFetch } from "@/lib/api";
import { AgentLayout } from "@/routes/AgentLayout";
import type { AppContext } from "@/routes/AppLayout";

type Agent = {
  id: string;
  name: string;
  active_version_id: string | null;
  created_at: string;
  deleted_at: string | null;
  publish_status: "publishing" | "ready" | "failed";
  publish_failure_reason?: string | null;
};

type AgentSessionSummary = {
  id: string;
  name?: string | null;
  message_count: number;
  created_at: string;
  last_message_created_at?: string | null;
};

type AgentSessionsResponse = {
  agent: Agent;
  sessions: AgentSessionSummary[];
};

function formatDateTime(value?: string | null) {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(date);
}

export default function AgentSessions() {
  const ctx = useOutletContext<AppContext>();
  const { agentId } = useParams<{ agentId: string }>();
  const [data, setData] = useState<AgentSessionsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [retryingDeploy, setRetryingDeploy] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);

  useEffect(() => {
    if (!agentId) return;
    let cancelled = false;
    let pollTimer: ReturnType<typeof setTimeout> | null = null;
    setData(null);
    setError(null);

    const load = () => {
      apiFetch<AgentSessionsResponse>(
        `/v1/organizations/${ctx.currentOrg.id}/agents/${agentId}/sessions`
      )
        .then((resp) => {
          if (cancelled) return;
          setData(resp);
          if (
            resp.agent.active_version_id === null &&
            resp.agent.publish_status === "publishing"
          ) {
            pollTimer = setTimeout(load, 2000);
          }
        })
        .catch((e) => {
          if (!cancelled) setError(e instanceof Error ? e.message : String(e));
        });
    };

    load();

    return () => {
      cancelled = true;
      if (pollTimer) clearTimeout(pollTimer);
    };
  }, [ctx.currentOrg.id, agentId, refreshKey]);

  const handleRetryDeploy = async () => {
    setRetryingDeploy(true);
    setError(null);
    try {
      await apiFetch(`/v1/organizations/${ctx.currentOrg.id}/agents/starter`, {
        method: "POST",
      });
      setRefreshKey((value) => value + 1);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setRetryingDeploy(false);
    }
  };

  return (
    <AgentLayout activeTab="sessions" agent={data?.agent ?? null}>
      {error && (
        <div className="mb-6 border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {error}
        </div>
      )}

      {data === null && !error ? (
        <div className="text-sm text-muted-foreground">loading…</div>
      ) : data && data.agent.publish_status === "failed" ? (
        <div className="border border-destructive/50 bg-destructive/10 p-4">
          <h2 className="text-sm font-medium">Agent deployment failed</h2>
          <p className="mt-1 text-sm text-muted-foreground">
            {data.agent.publish_failure_reason ||
              "The sample agent could not be deployed."}
          </p>
          <Button
            type="button"
            size="sm"
            className="mt-3"
            onClick={handleRetryDeploy}
            disabled={retryingDeploy}
          >
            {retryingDeploy ? "Retrying…" : "Retry deploy"}
          </Button>
        </div>
      ) : data && data.agent.active_version_id === null ? (
        <div className="border border-border bg-card p-4">
          <h2 className="text-sm font-medium">Deploying agent…</h2>
          <p className="mt-1 text-sm text-muted-foreground">
            Your sample agent has been created. This page will update as soon as
            its first version is ready.
          </p>
        </div>
      ) : data && data.sessions.length === 0 && agentId ? (
        <SessionQuickStart mode="create" agentId={agentId} />
      ) : (
        <div className="divide-y divide-border border border-border bg-card">
          {data?.sessions.map((session) => {
            const sessionName = session.name?.trim() || null;
            const createdAt = formatDateTime(session.created_at);
            const lastMessageAt = formatDateTime(session.last_message_created_at);

            return (
              <Link
                key={session.id}
                to={`/agents/${agentId}/sessions/${session.id}`}
                className="group flex items-center justify-between gap-4 px-4 py-3 transition-colors hover:bg-muted/40 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                <div className="flex min-w-0 flex-col gap-0.5">
                  {sessionName ? (
                    <span className="truncate text-sm text-foreground">
                      {sessionName}
                    </span>
                  ) : (
                    <code className="truncate font-mono text-sm text-foreground">
                      {session.id}
                    </code>
                  )}
                  <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-muted-foreground">
                    {sessionName && (
                      <code className="font-mono text-muted-foreground">
                        {session.id}
                      </code>
                    )}
                    {sessionName && <span className="text-muted-foreground/50">·</span>}
                    <span>
                      {session.message_count}{" "}
                      {session.message_count === 1 ? "message" : "messages"}
                    </span>
                    {lastMessageAt && (
                      <>
                        <span className="text-muted-foreground/50">·</span>
                        <span>last message {lastMessageAt}</span>
                      </>
                    )}
                    {createdAt && (
                      <>
                        <span className="text-muted-foreground/50">·</span>
                        <span>created {createdAt}</span>
                      </>
                    )}
                  </div>
                </div>
                <ChevronRight className="h-4 w-4 shrink-0 text-muted-foreground transition-colors group-hover:text-foreground" />
              </Link>
            );
          })}
        </div>
      )}
    </AgentLayout>
  );
}
