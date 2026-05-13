import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useOutletContext } from "react-router-dom";
import { Check, ChevronDown, Copy, Plus, Search } from "lucide-react";
import * as DialogPrimitive from "@radix-ui/react-dialog";

import { cn } from "@/lib/utils";

import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { apiFetch } from "@/lib/api";
import type { AppContext } from "@/routes/AppLayout";

const STARTER_PROMPT =
  "Using dari.dev/llms.txt, build and deploy me a customer support agent.";

const SORT_OPTIONS = ["newest", "oldest", "name-asc", "name-desc"] as const;
type SortOption = (typeof SORT_OPTIONS)[number];

const SORT_LABELS: Record<SortOption, string> = {
  newest: "Newest first",
  oldest: "Oldest first",
  "name-asc": "Name A–Z",
  "name-desc": "Name Z–A",
};

type Agent = {
  id: string;
  name: string;
  active_version_id: string | null;
  created_at: string;
  deleted_at: string | null;
  publish_status: "publishing" | "ready" | "failed";
  publish_failure_reason?: string | null;
};

type AgentsResponse = {
  agents: Agent[];
};

type CreateStarterResponse = {
  agent_id: string;
  version_id?: string | null;
  active_version_id?: string | null;
  publish_status?: "publishing" | "ready" | "failed";
  publish_failure_reason?: string | null;
};

export default function AgentsIndex() {
  const ctx = useOutletContext<AppContext>();
  const navigate = useNavigate();
  const [agents, setAgents] = useState<Agent[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [sortBy, setSortBy] = useState<SortOption>("newest");
  const [creatingStarter, setCreatingStarter] = useState(false);
  const [addOpen, setAddOpen] = useState(false);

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

  const visibleAgents = useMemo(() => {
    if (!agents) return [];

    const query = searchQuery.trim().toLowerCase();
    const filtered = query
      ? agents.filter(
          (agent) =>
            agent.name.toLowerCase().includes(query) ||
            agent.id.toLowerCase().includes(query)
        )
      : agents;

    return [...filtered].sort((a, b) => compareAgents(a, b, sortBy));
  }, [agents, searchQuery, sortBy]);

  const handleCreateStarter = async () => {
    setCreatingStarter(true);
    setError(null);
    try {
      const resp = await apiFetch<CreateStarterResponse>(
        `/v1/organizations/${ctx.currentOrg.id}/agents/starter`,
        { method: "POST" }
      );
      navigate(`/agents/${resp.agent_id}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setCreatingStarter(false);
    }
  };

  return (
    <div className="px-6 py-6">
      <div className="mb-6 flex items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-medium">Agents</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Agents published to {ctx.currentOrg.name}.
          </p>
        </div>
        {agents && agents.length > 0 ? (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => setAddOpen(true)}
            className="shrink-0 bg-white text-black hover:bg-white/90"
          >
            <Plus className="mr-1 h-4 w-4" />
            New Agent
          </Button>
        ) : null}
      </div>

      {error && (
        <div className="mb-6 border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {error}
        </div>
      )}

      {agents === null && !error ? (
        <div className="text-sm text-muted-foreground">loading…</div>
      ) : agents && agents.length === 0 ? (
        <EmptyState
          orgName={ctx.currentOrg.name}
          creating={creatingStarter}
          onCreateStarter={handleCreateStarter}
        />
      ) : agents ? (
        <>
          <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="relative sm:max-w-sm sm:flex-1">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
              <Input
                type="search"
                value={searchQuery}
                onChange={(event) => setSearchQuery(event.target.value)}
                placeholder="Search agents…"
                aria-label="Search agents"
                className="pl-9"
              />
            </div>
            <div className="flex items-center gap-2">
              <span className="text-sm text-muted-foreground">Sort</span>
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button
                    type="button"
                    variant="outline"
                    aria-label="Sort agents"
                    className="min-w-[160px] justify-between gap-2"
                  >
                    <span>{SORT_LABELS[sortBy]}</span>
                    <ChevronDown className="h-4 w-4 opacity-50" />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  <DropdownMenuRadioGroup
                    value={sortBy}
                    onValueChange={(value) =>
                      setSortBy(value as SortOption)
                    }
                  >
                    {SORT_OPTIONS.map((option) => (
                      <DropdownMenuRadioItem key={option} value={option}>
                        {SORT_LABELS[option]}
                      </DropdownMenuRadioItem>
                    ))}
                  </DropdownMenuRadioGroup>
                </DropdownMenuContent>
              </DropdownMenu>
            </div>
          </div>

          {visibleAgents.length === 0 ? (
            <NoSearchResults onClear={() => setSearchQuery("")} />
          ) : (
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              {visibleAgents.map((agent) => (
                <Card
                  key={agent.id}
                  className="group relative transition-colors hover:border-brand-dark hover:[&_[data-card-title]]:text-brand-dark"
                >
                  <Link
                    to={`/agents/${agent.id}`}
                    aria-label={`Open ${agent.name}`}
                    className="absolute inset-0 z-0 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                  />
                  <CardHeader className="pointer-events-none relative z-10 flex flex-col gap-1.5 space-y-0">
                    <CardTitle data-card-title>{agent.name}</CardTitle>
                    <CardDescription>
                      created {formatDate(agent.created_at)}
                    </CardDescription>
                  </CardHeader>
                  <CardContent className="pointer-events-none relative z-10 flex flex-col gap-1 text-xs text-muted-foreground">
                    <div>
                      <span className="uppercase tracking-widest">id</span>{" "}
                      <code className="text-foreground">{agent.id}</code>
                    </div>
                    <div>
                      <span className="uppercase tracking-widest">version</span>{" "}
                      <code className="text-foreground">
                        {agent.active_version_id ??
                          (agent.publish_status === "failed"
                            ? "Failed"
                            : "Deploying…")}
                      </code>
                    </div>
                  </CardContent>
                </Card>
              ))}
            </div>
          )}
        </>
      ) : null}

      <BuildYourOwnDialog open={addOpen} onOpenChange={setAddOpen} />
    </div>
  );
}

function NoSearchResults({ onClear }: { onClear: () => void }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>No agents found</CardTitle>
        <CardDescription>
          Try another search term or clear the search to see all agents.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <Button type="button" variant="outline" onClick={onClear}>
          Clear search
        </Button>
      </CardContent>
    </Card>
  );
}

function EmptyState({
  orgName,
  creating,
  onCreateStarter,
}: {
  orgName: string;
  creating: boolean;
  onCreateStarter: () => void;
}) {
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-col gap-4 border border-destructive/50 bg-destructive/10 p-4">
        <div className="space-y-1">
          <h3 className="text-sm font-medium">Try a Sample Agent</h3>
          <p className="text-sm text-muted-foreground">
            A ready-to-run Pi agent in {orgName} with built-in file tools and a
            custom{" "}
            <code className="rounded bg-background px-1 py-0.5 text-xs">
              repo_search
            </code>{" "}
            tool.
          </p>
        </div>
        <Button
          type="button"
          size="sm"
          onClick={onCreateStarter}
          disabled={creating}
          className="w-fit shrink-0"
        >
          {creating ? "Creating…" : "Create Sample Agent"}
        </Button>
      </div>

      <div className="flex flex-col gap-4 py-4">
        <div className="space-y-1">
          <h3 className="text-sm font-medium">
            …or copy and paste a prompt to your coding agent
          </h3>
          <p className="text-sm text-muted-foreground">
            Paste this into Claude Code, Codex, Pi, OpenCode, or any coding
            agent to scaffold one tailored to your product.
          </p>
        </div>
        <CopyableInlinePrompt value={STARTER_PROMPT} />
      </div>
    </div>
  );
}

function BuildYourOwnDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay
          className={cn(
            "fixed inset-0 z-50 bg-black/70 backdrop-blur-sm",
            "data-[state=open]:animate-in data-[state=closed]:animate-out",
            "data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0"
          )}
        />
        <DialogPrimitive.Content
          className={cn(
            "fixed left-1/2 top-1/2 z-50 w-full max-w-xl -translate-x-1/2 -translate-y-1/2",
            "border border-border bg-card p-8 shadow-lg",
            "focus:outline-none",
            "data-[state=open]:animate-in data-[state=closed]:animate-out",
            "data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0",
            "data-[state=closed]:zoom-out-95 data-[state=open]:zoom-in-95"
          )}
        >
          <DialogPrimitive.Title className="text-base font-medium text-foreground">
            Build with a coding agent
          </DialogPrimitive.Title>
          <DialogPrimitive.Description className="mt-2 text-sm text-muted-foreground">
            Paste this into Claude Code, Codex, Pi, OpenCode, or any coding
            agent to scaffold one tailored to your product.
          </DialogPrimitive.Description>
          <div className="mt-4">
            <CopyableInlinePrompt value={STARTER_PROMPT} />
          </div>
          <div className="mt-6 flex justify-end">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => onOpenChange(false)}
            >
              Close
            </Button>
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

function CopyableInlinePrompt({ value }: { value: string }) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    await navigator.clipboard.writeText(value);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <button
      type="button"
      onClick={handleCopy}
      className="group flex w-full items-center gap-3 rounded-md border border-border bg-muted/40 p-4 text-left transition-colors hover:border-brand-dark hover:bg-muted/60"
    >
      <code className="flex-1 text-sm text-foreground">{value}</code>
      <span className="shrink-0 text-muted-foreground group-hover:text-foreground">
        {copied ? (
          <Check className="h-4 w-4 text-brand" />
        ) : (
          <Copy className="h-4 w-4" />
        )}
      </span>
    </button>
  );
}

function compareAgents(a: Agent, b: Agent, sortBy: SortOption): number {
  switch (sortBy) {
    case "oldest":
      return getTime(a.created_at) - getTime(b.created_at);
    case "name-asc":
      return a.name.localeCompare(b.name, undefined, { sensitivity: "base" });
    case "name-desc":
      return b.name.localeCompare(a.name, undefined, { sensitivity: "base" });
    case "newest":
    default:
      return getTime(b.created_at) - getTime(a.created_at);
  }
}

function getTime(iso: string): number {
  const time = new Date(iso).getTime();
  return Number.isNaN(time) ? 0 : time;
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
