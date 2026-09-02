import { useEffect, useMemo, useState } from "react";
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
import { useOfficialEvals } from "@/hooks/useOfficialEvals";
import type {
  EvalSummary,
  OfficialEvalObservation,
  OfficialEvalSource,
} from "@/lib/auth";
import {
  groupPublicEvalsBySource,
  type EvalSourceGroup,
} from "@/lib/evalSourceGroups";
import { formatScoreRange } from "@/lib/evalScoreRange";
import { formatDate } from "@/lib/utils";
import type { AppContext } from "@/routes/AppLayout";

type EvalTab = "your" | "public";

type OfficialReportGroup = {
  key: string;
  source: OfficialEvalSource;
  observations: OfficialEvalObservation[];
};

export default function Evals() {
  const ctx = useOutletContext<AppContext>();
  const { evals, error: evalsError } = useEvals(ctx.currentOrg.id);
  const { catalog, error: officialError } = useOfficialEvals(ctx.currentOrg.id);
  const [activeTab, setActiveTab] = useState<EvalTab>("your");

  const yourEvals =
    evals?.filter((item) => item.organization_id !== null) ?? [];
  const externalEvals =
    evals?.filter((item) => item.organization_id === null) ?? [];

  useEffect(() => {
    if (evals !== null && yourEvals.length === 0) {
      setActiveTab("public");
    }
  }, [evals, yourEvals.length]);

  return (
    <div className="px-6 py-6">
      <div className="mb-6 flex items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-medium">Evals</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Your Evals and Dari-curated results from official model-company
            reports.
          </p>
        </div>
        {yourEvals.length > 0 ? (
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

      {evalsError ? (
        <div className="mb-6 border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {evalsError}
        </div>
      ) : null}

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
          evals === null ? (
            evalsError ? null : (
              <div className="text-sm text-muted-foreground">Loading…</div>
            )
          ) : yourEvals.length > 0 ? (
            <EvalGrid evals={yourEvals} />
          ) : (
            <EmptyState />
          )
        ) : (
          <PublicEvalCatalog
            catalog={catalog}
            officialError={officialError}
            externalEvals={externalEvals}
          />
        )}
      </div>
    </div>
  );
}

function PublicEvalCatalog({
  catalog,
  officialError,
  externalEvals,
}: {
  catalog: ReturnType<typeof useOfficialEvals>["catalog"];
  officialError: string | null;
  externalEvals: EvalSummary[];
}) {
  const groups = useMemo(
    () => groupOfficialReports(catalog?.observations ?? []),
    [catalog],
  );
  const externalGroups = useMemo(
    () => groupPublicEvalsBySource(externalEvals),
    [externalEvals],
  );
  const withoutResults =
    catalog?.coverage.filter(
      (item) =>
        !catalog.observations.some(
          (result) => result.model_id === item.model_id,
        ),
    ) ?? [];

  return (
    <div className="space-y-6">
      <section className="space-y-4" aria-labelledby="official-reports-heading">
        <div>
          <h2 id="official-reports-heading" className="text-sm font-medium">
            Official Reports
          </h2>
          <p className="mt-1 text-xs text-muted-foreground">
            First-party benchmark results published by each model company.
          </p>
        </div>
        {officialError ? (
          <div className="border border-destructive/50 bg-destructive/10 p-3 text-sm">
            {officialError}
          </div>
        ) : catalog === null ? (
          <div className="text-sm text-muted-foreground">
            Loading Official Reports…
          </div>
        ) : (
          <>
            <div className="border border-brand/40 bg-brand/10 p-3 text-xs text-muted-foreground">
              <span className="font-medium text-foreground">
                Reported, Not Rerun.
              </span>{" "}
              {catalog.methodology}
            </div>
            {groups.map((group) => (
              <OfficialReportSection key={group.key} group={group} />
            ))}
            {withoutResults.length > 0 ? (
              <div className="border border-border bg-muted/20 p-4">
                <h2 className="text-sm font-medium">
                  Models Without Published Results
                </h2>
                <p className="mt-1 text-xs text-muted-foreground">
                  These supported models have no qualifying first-party
                  benchmark result in the reviewed catalog yet.
                </p>
                <div className="mt-3 flex flex-wrap gap-x-4 gap-y-2 text-xs text-foreground">
                  {withoutResults.map((item) => (
                    <span key={item.model_id}>{item.display_name}</span>
                  ))}
                </div>
              </div>
            ) : null}
          </>
        )}
      </section>

      <section
        className="space-y-4"
        aria-labelledby="external-benchmarks-heading"
      >
        <div>
          <h2 id="external-benchmarks-heading" className="text-sm font-medium">
            External Benchmarks
          </h2>
          <p className="mt-1 text-xs text-muted-foreground">
            Third-party leaderboards retained separately for comparison and
            router workflows.
          </p>
        </div>
        {externalGroups.length > 0 ? (
          externalGroups.map((group) => (
            <ExternalEvalSourceSection key={group.key} group={group} />
          ))
        ) : (
          <div className="border border-border bg-muted/20 p-4 text-sm text-muted-foreground">
            No External Benchmarks are available yet.
          </div>
        )}
      </section>
    </div>
  );
}

function ExternalEvalSourceSection({ group }: { group: EvalSourceGroup }) {
  const [open, setOpen] = useState(false);
  return (
    <section aria-label={group.label} className="border border-border">
      <div className="flex items-stretch bg-muted/20">
        <button
          type="button"
          onClick={() => setOpen((current) => !current)}
          aria-expanded={open}
          className="flex min-w-0 flex-1 items-center gap-2.5 px-4 py-3 text-left transition-colors hover:bg-muted/30 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring"
        >
          <ChevronRight
            className={`h-4 w-4 shrink-0 text-muted-foreground transition-transform ${open ? "rotate-90" : ""}`}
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

function OfficialReportSection({ group }: { group: OfficialReportGroup }) {
  return (
    <section className="border border-border">
      <div className="flex items-center justify-between gap-4 bg-muted/20 px-4 py-3">
        <div className="min-w-0">
          <h2 className="truncate text-sm font-medium">{group.source.title}</h2>
          <p className="mt-1 text-xs text-muted-foreground">
            {group.source.publisher} · {group.observations.length}{" "}
            {group.observations.length === 1 ? "Result" : "Results"}
          </p>
        </div>
        <a
          href={group.source.url}
          target="_blank"
          rel="noreferrer"
          className="flex shrink-0 items-center gap-1.5 text-xs text-muted-foreground transition-colors hover:text-brand focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          Official Report
          <ExternalLink className="h-3 w-3" />
        </a>
      </div>
      <div className="overflow-x-auto border-t border-border">
        <table className="w-full min-w-[760px] text-left text-xs">
          <thead className="border-b border-border text-muted-foreground">
            <tr>
              <th className="px-3 py-2 font-normal uppercase tracking-widest">
                Model
              </th>
              <th className="px-3 py-2 font-normal uppercase tracking-widest">
                Benchmark
              </th>
              <th className="px-3 py-2 text-right font-normal uppercase tracking-widest">
                Score
              </th>
              <th className="px-3 py-2 font-normal uppercase tracking-widest">
                Thinking
              </th>
              <th className="px-3 py-2 font-normal uppercase tracking-widest">
                Harness
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {group.observations.map((item) => (
              <tr key={item.id} className="hover:bg-muted/20">
                <td className="px-3 py-2 text-foreground">{item.model_id}</td>
                <td className="px-3 py-2">
                  <span className="text-foreground">{item.benchmark}</span>
                  {item.benchmark_version ? (
                    <span className="ml-1 text-muted-foreground">
                      v{item.benchmark_version}
                    </span>
                  ) : null}
                </td>
                <td className="px-3 py-2 text-right text-foreground">
                  {formatOfficialScore(item)}
                </td>
                <td className="px-3 py-2">
                  <span className="text-foreground">
                    {item.thinking_level ?? "Not Mapped"}
                  </span>
                  <span className="ml-1 text-muted-foreground">
                    ({item.published_inference_setting})
                  </span>
                </td>
                <td className="px-3 py-2 text-muted-foreground">
                  {item.harness ?? "Not Reported"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function groupOfficialReports(
  observations: OfficialEvalObservation[],
): OfficialReportGroup[] {
  const groups = new Map<string, OfficialReportGroup>();
  for (const observation of observations) {
    const key = `${observation.source.publisher}:${observation.source.url}`;
    const group = groups.get(key);
    if (group) {
      group.observations.push(observation);
    } else {
      groups.set(key, {
        key,
        source: observation.source,
        observations: [observation],
      });
    }
  }
  return [...groups.values()].sort((left, right) =>
    left.source.publisher.localeCompare(right.source.publisher),
  );
}

function formatOfficialScore(item: OfficialEvalObservation): string {
  if (item.unit === "percent") return `${item.score}%`;
  return item.score.toLocaleString();
}

function EvalGrid({
  evals,
  showSource = false,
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
  showSource: boolean;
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
          <CardTitle
            data-card-title
            className="min-w-0 break-words leading-snug"
          >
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
          Upload model benchmark scores like SWE-bench results and compare
          models in one scorecard.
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
