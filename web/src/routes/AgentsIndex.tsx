import { useEffect, useState } from "react";
import { useOutletContext } from "react-router-dom";

import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { apiFetch } from "@/lib/api";
import type { AppContext } from "@/routes/AppLayout";

type Agent = {
  id: string;
  name: string;
  active_version_id: string | null;
  created_at: string;
  deleted_at: string | null;
};

type AgentsResponse = {
  agents: Agent[];
};

export default function AgentsIndex() {
  const ctx = useOutletContext<AppContext>();
  const [agents, setAgents] = useState<Agent[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    apiFetch<AgentsResponse>(
      `/v1/organizations/${ctx.currentOrg.id}/agents`
    )
      .then((resp) => {
        if (!cancelled) setAgents(resp.agents);
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [ctx.currentOrg.id]);

  return (
    <div className="px-6 py-6">
      <div className="mb-6">
        <h1 className="text-xl font-medium">Agents</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Agents published to {ctx.currentOrg.name}.
        </p>
      </div>

      {error && (
        <div className="mb-6 border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {error}
        </div>
      )}

      {agents === null && !error ? (
        <div className="text-sm text-muted-foreground">loading…</div>
      ) : agents && agents.length === 0 ? (
        <Card>
          <CardHeader>
            <CardTitle>No agents yet</CardTitle>
            <CardDescription>
              Publish one with the CLI:{" "}
              <code className="text-foreground">dari deploy</code>
            </CardDescription>
          </CardHeader>
        </Card>
      ) : (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          {agents?.map((agent) => (
            <Card
              key={agent.id}
              className="cursor-pointer transition-colors hover:border-brand-dark hover:[&_[data-card-title]]:text-brand-dark"
            >
              <CardHeader>
                <CardTitle data-card-title>{agent.name}</CardTitle>
                <CardDescription>
                  created {formatDate(agent.created_at)}
                </CardDescription>
              </CardHeader>
              <CardContent className="flex flex-col gap-1 text-xs text-muted-foreground">
                <div>
                  <span className="uppercase tracking-widest">id</span>{" "}
                  <code className="text-foreground">{agent.id}</code>
                </div>
                <div>
                  <span className="uppercase tracking-widest">version</span>{" "}
                  <code className="text-foreground">
                    {agent.active_version_id ?? "—"}
                  </code>
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}

function formatDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}
