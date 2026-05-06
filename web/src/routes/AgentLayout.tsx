import { ReactNode, useEffect, useState } from "react";
import { Link, NavLink, useOutletContext, useParams } from "react-router-dom";
import { ArrowLeft } from "lucide-react";

import { apiFetch } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { AppContext } from "@/routes/AppLayout";

type Agent = {
  id: string;
  name: string;
  active_version_id: string | null;
  created_at: string;
  deleted_at: string | null;
};

type AgentSessionsResponse = {
  agent: Agent;
  sessions: { id: string; message_count: number }[];
};

type AgentLayoutProps = {
  activeTab: "sessions" | "versions" | "settings";
  children: ReactNode;
  agent?: Agent | null;
};

const agentCache = new Map<string, Agent>();

export function AgentLayout({ activeTab, children, agent }: AgentLayoutProps) {
  const ctx = useOutletContext<AppContext>();
  const { agentId } = useParams<{ agentId: string }>();
  const cacheKey = agentId ? `${ctx.currentOrg.id}:${agentId}` : null;
  const [fetched, setFetched] = useState<Agent | null>(() =>
    cacheKey ? agentCache.get(cacheKey) ?? null : null
  );

  useEffect(() => {
    if (!cacheKey || !agentId) return;

    if (agent !== undefined) {
      if (agent !== null) {
        agentCache.set(cacheKey, agent);
        setFetched(agent);
      } else {
        setFetched(agentCache.get(cacheKey) ?? null);
      }
      return;
    }

    const cached = agentCache.get(cacheKey);
    if (cached) {
      setFetched(cached);
      return;
    }

    let cancelled = false;
    apiFetch<AgentSessionsResponse>(
      `/v1/organizations/${ctx.currentOrg.id}/agents/${agentId}/sessions`
    )
      .then((resp) => {
        if (cancelled) return;
        agentCache.set(cacheKey, resp.agent);
        setFetched(resp.agent);
      })
      .catch(() => {
        // Header just shows a placeholder if the agent fetch fails — the
        // child route is responsible for surfacing the actual error.
      });
    return () => {
      cancelled = true;
    };
  }, [ctx.currentOrg.id, agentId, cacheKey, agent]);

  const resolved = agent ?? fetched;

  return (
    <div className="px-6 py-6">
      <Link
        to="/agents"
        className="mb-4 inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="h-4 w-4" />
        Agents
      </Link>

      <div className="mb-4">
        <h1 className="text-xl font-medium">{resolved?.name ?? "Agent"}</h1>
        <p className="mt-1 font-mono text-xs text-muted-foreground">
          {resolved?.id ?? agentId}
        </p>
      </div>

      <div className="mb-6 flex gap-6 border-b border-border">
        <TabLink to={`/agents/${agentId}`} active={activeTab === "sessions"} end>
          Sessions
        </TabLink>
        <TabLink
          to={`/agents/${agentId}/versions`}
          active={activeTab === "versions"}
        >
          Versions
        </TabLink>
        <TabLink
          to={`/agents/${agentId}/settings`}
          active={activeTab === "settings"}
        >
          Settings
        </TabLink>
      </div>

      {children}
    </div>
  );
}

function TabLink({
  to,
  active,
  end,
  children,
}: {
  to: string;
  active: boolean;
  end?: boolean;
  children: ReactNode;
}) {
  return (
    <NavLink
      to={to}
      end={end}
      className={cn(
        "-mb-px border-b-2 px-1 pb-2 text-sm transition-colors",
        active
          ? "border-brand text-foreground"
          : "border-transparent text-muted-foreground hover:text-foreground"
      )}
    >
      {children}
    </NavLink>
  );
}
