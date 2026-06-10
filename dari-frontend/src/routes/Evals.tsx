import { useEffect, useState } from "react";
import { Link, useOutletContext } from "react-router-dom";
import { Plus } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { listEvals, type EvalSummary } from "@/lib/auth";
import { formatEvalSourceKind } from "@/lib/evalSourceKind";
import { formatScoreRange } from "@/lib/evalScoreRange";
import type { AppContext } from "@/routes/AppLayout";

export default function Evals() {
  const ctx = useOutletContext<AppContext>();
  const [evals, setEvals] = useState<EvalSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<"your" | "public">("your");

  useEffect(() => {
    let cancelled = false;
    listEvals(ctx.currentOrg.id)
      .then((items) => {
        if (!cancelled) setEvals(items);
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [ctx.currentOrg.id]);

  const globalEvals = evals?.filter((item) => item.visibility === "global") ?? [];
  const organizationEvals =
    evals?.filter((item) => item.visibility === "organization") ?? [];

  return (
    <div className="px-6 py-6">
      <div className="mb-6 flex items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-medium">Evals</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Model benchmark scorecards for {ctx.currentOrg.name}.
          </p>
        </div>
        {evals && evals.length > 0 ? (
          <Button
            asChild
            type="button"
            variant="outline"
            size="sm"
            className="shrink-0 bg-white text-black hover:bg-white/90"
          >
            <Link to="/evals/new">
              <Plus className="mr-1 h-4 w-4" />
              New Eval
            </Link>
          </Button>
        ) : null}
      </div>

      {error && (
        <div className="mb-6 border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {error}
        </div>
      )}

      {evals === null && !error ? (
        <div className="text-sm text-muted-foreground">loading…</div>
      ) : evals && evals.length === 0 ? (
        <EmptyState />
      ) : (
        <div className="space-y-4">
          <div className="flex border-b border-border">
            <TabButton
              active={activeTab === "your"}
              onClick={() => setActiveTab("your")}
            >
              Your Evals
            </TabButton>
            <TabButton
              active={activeTab === "public"}
              onClick={() => setActiveTab("public")}
            >
              Public Evals
            </TabButton>
          </div>
          {activeTab === "your" ? (
            organizationEvals.length > 0 ? (
              <EvalGrid evals={organizationEvals} />
            ) : (
              <EmptyState />
            )
          ) : globalEvals.length > 0 ? (
            <EvalGrid evals={globalEvals} />
          ) : (
            <div className="border border-border bg-muted/20 p-4 text-sm text-muted-foreground">
              No Public Evals are available yet.
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function TabButton({
  active,
  children,
  onClick,
}: {
  active: boolean;
  children: string;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`border-b px-3 py-2 text-sm ${
        active
          ? "border-foreground text-foreground"
          : "border-transparent text-muted-foreground hover:text-foreground"
      }`}
    >
      {children}
    </button>
  );
}

function EvalGrid({ evals }: { evals: EvalSummary[] }) {
  return (
    <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
      {evals.map((item) => (
        <EvalCard key={item.id} item={item} />
      ))}
    </div>
  );
}

function EvalCard({ item }: { item: EvalSummary }) {
  return (
    <Card className="group relative transition-colors hover:border-brand-dark hover:[&_[data-card-title]]:text-brand-dark">
      <Link
        to={`/evals/${item.id}`}
        aria-label={`Open ${item.name}`}
        className="absolute inset-0 z-0 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
      />
      <CardHeader className="pointer-events-none relative z-10 flex flex-col gap-0 space-y-0 p-4 pb-3">
        <div className="flex items-start justify-between gap-3">
          <CardTitle data-card-title>{item.name}</CardTitle>
          <span className="shrink-0 rounded border border-border bg-muted/40 px-1.5 py-0.5 text-[11px] text-muted-foreground">
            {formatEvalSourceKind(item.source_kind)}
          </span>
        </div>
        <CardDescription className="text-xs leading-snug">
          {item.description || "No description"}
        </CardDescription>
      </CardHeader>
      <CardContent className="pointer-events-none relative z-10 flex flex-col gap-1 p-4 pt-0 text-xs text-muted-foreground">
        <div>
          <span className="uppercase tracking-widest">range</span>{" "}
          <span className="text-foreground">
            {formatScoreRange(item.min_score, item.max_score)}
          </span>
        </div>
        <div>
          <span className="uppercase tracking-widest">scores</span>{" "}
          <span className="text-foreground">{item.row_count}</span>
        </div>
        <div>
          <span className="uppercase tracking-widest">updated</span>{" "}
          <span className="text-foreground">{formatDate(item.updated_at)}</span>
        </div>
      </CardContent>
    </Card>
  );
}

function EmptyState() {
  return (
    <div className="flex flex-col gap-4 border border-border bg-muted/20 p-4">
      <div className="space-y-1">
        <h3 className="text-sm font-medium">Create an eval scorecard</h3>
        <p className="text-sm text-muted-foreground">
          Upload model benchmark scores like SWE-bench results and compare models in
          one scorecard.
        </p>
      </div>
      <Button asChild type="button" size="sm" className="w-fit shrink-0">
        <Link to="/evals/new">
          <Plus className="mr-1 h-4 w-4" />
          New Eval
        </Link>
      </Button>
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
