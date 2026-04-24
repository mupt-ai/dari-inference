import { useEffect, useState } from "react";
import { useOutletContext } from "react-router-dom";
import { Check, Copy } from "lucide-react";

import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { apiFetch } from "@/lib/api";
import type { AppContext } from "@/routes/AppLayout";

const STARTER_PROMPT =
  "Using dari.dev/llms.txt, build and deploy me a customer support agent.";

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
        <EmptyState />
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

function EmptyState() {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    await navigator.clipboard.writeText(STARTER_PROMPT);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <Card>
      <CardHeader className="pb-4">
        <CardTitle>Deploy your first agent</CardTitle>
        <CardDescription>
          Paste this prompt into Claude Code, Codex, or whatever you use.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <button
          type="button"
          onClick={handleCopy}
          className="group flex w-full items-center gap-3 rounded-md border border-border bg-muted/40 p-4 text-left transition-colors hover:border-brand-dark hover:bg-muted/60"
        >
          <code className="flex-1 text-sm text-foreground">
            {STARTER_PROMPT}
          </code>
          <span className="shrink-0 text-muted-foreground group-hover:text-foreground">
            {copied ? (
              <Check className="h-4 w-4 text-brand" />
            ) : (
              <Copy className="h-4 w-4" />
            )}
          </span>
        </button>
      </CardContent>
    </Card>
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
