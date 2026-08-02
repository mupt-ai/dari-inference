import { useEffect, useState } from "react";
import { Link, useOutletContext } from "react-router-dom";
import { ChevronRight, ExternalLink, Plus } from "lucide-react";

import { TabButton } from "@/components/TabButton";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { useEvals } from "@/hooks/useEvals";
import type { EvalSummary } from "@/lib/auth";
import {
  groupPublicEvalsBySource,
  type EvalSourceGroup,
} from "@/lib/evalSourceGroups";
import { formatScoreRange } from "@/lib/evalScoreRange";
import { formatDate } from "@/lib/utils";
import type { AppContext } from "@/routes/AppLayout";

export default function Evals() {
  const ctx = useOutletContext<AppContext>();
  const { evals, error } = useEvals(ctx.currentOrg.id);
  const [activeTab, setActiveTab] = useState<"your" | "public">("your");

  const publicEvals = evals?.filter((item) => item.organization_id === null) ?? [];
  const publicSourceGroups = groupPublicEvalsBySource(publicEvals);
  const organizationEvals =
    evals?.filter((item) => item.organization_id !== null) ?? [];

  useEffect(() => {
    if (evals === null) return;
    if (organizationEvals.length === 0 && publicEvals.length > 0) {
      setActiveTab("public");
    }
  }, [evals, publicEvals.length, organizationEvals.length]);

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
        <div className="text-sm text-muted-foreground">Loading…</div>
      ) : evals && evals.length === 0 ? (
        <EmptyState />
      ) : (
        <div className="space-y-4">
          <div className="flex gap-6 border-b border-border">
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
          ) : publicSourceGroups.length > 0 ? (
            <div className="space-y-4">
              {publicSourceGroups.map((group) => (
                <PublicEvalSourceSection key={group.key} group={group} />
              ))}
            </div>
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

function PublicEvalSourceSection({ group }: { group: EvalSourceGroup }) {
  const [open, setOpen] = useState(true);
  return (
    <section aria-label={group.label} className="border border-border">
      <div className="flex items-stretch bg-muted/20">
        <button
          type="button"
          onClick={() => setOpen((prev) => !prev)}
          aria-expanded={open}
          className="flex min-w-0 flex-1 items-center gap-2.5 px-4 py-3 text-left transition-colors hover:bg-muted/30 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring"
        >
          <ChevronRight
            className={`h-4 w-4 shrink-0 text-muted-foreground transition-transform ${
              open ? "rotate-90" : ""
            }`}
          />
          <span className="truncate text-sm font-medium">{group.label}</span>
          <span className="shrink-0 text-xs uppercase tracking-widest text-muted-foreground">
            {group.items.length} {group.items.length === 1 ? "Eval" : "Evals"}
          </span>
        </button>
        {group.homepageUrl && group.homepageHost ? (
          <a
            href={group.homepageUrl}
            target="_blank"
            rel="noreferrer"
            aria-label={`Open the ${group.label} website`}
            className="flex shrink-0 items-center gap-1.5 border-l border-border px-4 text-xs text-muted-foreground transition-colors hover:bg-muted/30 hover:text-brand focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring"
          >
            {group.homepageHost}
            <ExternalLink className="h-3 w-3" />
          </a>
        ) : null}
      </div>
      {open ? (
        <div className="border-t border-border p-4">
          <EvalGrid evals={group.items} showSource />
        </div>
      ) : null}
    </section>
  );
}

function EvalGrid({
  evals,
  showSource,
}: {
  evals: EvalSummary[];
  showSource?: boolean;
}) {
  return (
    <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
      {evals.map((item) => (
        <EvalCard key={item.id} item={item} showSource={showSource} />
      ))}
    </div>
  );
}

function EvalCard({
  item,
  showSource,
}: {
  item: EvalSummary;
  showSource?: boolean;
}) {
  return (
    <Card className="group relative transition-colors hover:border-brand-dark hover:[&_[data-card-title]]:text-brand-dark">
      <Link
        to={`/evals/${item.id}`}
        aria-label={`Open ${item.name}`}
        className="absolute inset-0 z-0 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
      />
      <CardHeader className="pointer-events-none relative z-10 block space-y-0 p-4 pb-3">
        <div className="flex items-start justify-between gap-2">
          <CardTitle data-card-title className="min-w-0 break-words leading-snug">
            {item.name}
          </CardTitle>
          {showSource && item.source_url ? (
            <a
              href={item.source_url}
              target="_blank"
              rel="noreferrer"
              aria-label={`Open the source leaderboard for ${item.name}`}
              className="pointer-events-auto -m-1 shrink-0 p-1 text-muted-foreground transition-colors hover:text-brand"
            >
              <ExternalLink className="h-3.5 w-3.5" />
            </a>
          ) : null}
        </div>
        <CardDescription className="min-w-0 break-words text-xs leading-snug">
          {item.description || "No Description"}
        </CardDescription>
      </CardHeader>
      <CardContent className="pointer-events-none relative z-10 flex flex-col gap-1 p-4 pt-0 text-xs text-muted-foreground">
        <div>
          <span className="uppercase tracking-widest">Range</span>{" "}
          <span className="text-foreground">
            {formatScoreRange(item.min_score, item.max_score)}
          </span>
        </div>
        <div>
          <span className="uppercase tracking-widest">Updated</span>{" "}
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
        <h3 className="text-sm font-medium">Create An Eval Scorecard</h3>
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
