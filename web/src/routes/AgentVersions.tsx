import { useEffect, useState } from "react";
import { Link, useOutletContext, useParams } from "react-router-dom";
import { CheckCircle2, ChevronRight } from "lucide-react";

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

type AgentVersion = {
  id: string;
  agent_id: string;
  source_snapshot_id: string | null;
  created_at: string;
  created_by_api_key_id: string | null;
  is_active: boolean;
  archive_sha256: string | null;
  size_bytes: number | null;
};

type AgentVersionsResponse = {
  agent: Agent;
  versions: AgentVersion[];
};

export default function AgentVersions() {
  const ctx = useOutletContext<AppContext>();
  const { agentId } = useParams<{ agentId: string }>();
  const [data, setData] = useState<AgentVersionsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!agentId) return;
    let cancelled = false;
    setData(null);
    setError(null);
    apiFetch<AgentVersionsResponse>(
      `/v1/organizations/${ctx.currentOrg.id}/agents/${agentId}/versions`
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
    <AgentLayout activeTab="versions" agent={data?.agent ?? null}>
      {error && (
        <div className="mb-6 border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {error}
        </div>
      )}

      {data === null && !error ? (
        <div className="text-sm text-muted-foreground">loading…</div>
      ) : data && data.versions.length === 0 ? (
        <div className="border border-border bg-card p-6 text-sm text-muted-foreground">
          No versions yet.
        </div>
      ) : (
        <div className="divide-y divide-border border border-border bg-card">
          {data?.versions.map((version) => (
            <Link
              key={version.id}
              to={`/agents/${agentId}/versions/${version.id}`}
              className="group flex items-center justify-between gap-4 px-4 py-3 transition-colors hover:bg-muted/40 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
            >
              <div className="flex min-w-0 flex-col gap-1">
                <div className="flex items-center gap-2">
                  <code className="truncate font-mono text-sm text-foreground">
                    {version.id}
                  </code>
                  {version.is_active && (
                    <span className="inline-flex items-center gap-1 border border-brand/40 px-1.5 py-0.5 text-[10px] uppercase tracking-widest text-brand">
                      <CheckCircle2 className="h-3 w-3" /> Active
                    </span>
                  )}
                </div>
                <span className="text-xs text-muted-foreground">
                  {formatDateTime(version.created_at)}
                  {version.archive_sha256 ? ` · ${shortHash(version.archive_sha256)}` : ""}
                  {version.size_bytes !== null ? ` · ${formatBytes(version.size_bytes)}` : ""}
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

function shortHash(hash: string): string {
  return hash.length > 12 ? hash.slice(0, 12) : hash;
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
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
