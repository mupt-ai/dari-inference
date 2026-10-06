import { useEffect, useMemo, useState } from "react";
import { Link, useOutletContext, useSearchParams } from "react-router-dom";
import { ExternalLink, Plus, X } from "lucide-react";

import { EvalModelFilterDialog } from "@/components/EvalModelFilterDialog";
import { ListSearchControl } from "@/components/ListSearchSortControls";
import { TabButton } from "@/components/TabButton";
import { Button } from "@/components/ui/button";
import { useEvals } from "@/hooks/useEvals";
import { useRouterModelCatalog } from "@/hooks/useRouterModelCatalog";
import type { EvalSummary } from "@/lib/auth";
import {
  buildEvalFilterModelGroups,
  evalMatchesModelFilter,
  parseEvalModelFilter,
  withEvalModelFilter,
  type EvalModelFilter,
} from "@/lib/evalModelFilter";
import {
  formatCost,
  formatResultScore,
  modelVendor,
  pickLabel,
} from "@/lib/evalResults";
import {
  evalMatchesSearch,
  groupPublicEvalsBySource,
  type EvalSourceGroup,
} from "@/lib/evalSourceGroups";
import { thinkingLevelLabel } from "@/lib/reasoning";
import { formatDate } from "@/lib/utils";
import type { AppContext } from "@/routes/AppLayout";

type ModelLabel = (modelId: string) => string;

export default function Evals() {
  const ctx = useOutletContext<AppContext>();
  const { evals, error } = useEvals(ctx.currentOrg.id);
  // The catalog names scored models and marks which are the org's own; cards fall back to
  // model IDs, and the filter to no Your Models group, if it fails to load.
  const { models: catalogModels } = useRouterModelCatalog(ctx.currentOrg.id);
  const [activeTab, setActiveTab] = useState<"your" | "public">("your");
  const [search, setSearch] = useState("");
  const [searchParams, setSearchParams] = useSearchParams();
  const modelFilter = useMemo(
    () => parseEvalModelFilter(searchParams),
    [searchParams],
  );
  const setModelFilter = (next: EvalModelFilter) =>
    setSearchParams(withEvalModelFilter(searchParams, next), { replace: true });
  const filterModelGroups = useMemo(
    () =>
      buildEvalFilterModelGroups(
        evals ?? [],
        new Set(
          catalogModels.filter((model) => model.custom).map((model) => model.id),
        ),
      ),
    [evals, catalogModels],
  );
  const modelLabel = useMemo(() => {
    const names = new Map(
      catalogModels.map((model) => [model.id, model.display_name]),
    );
    return (modelId: string) => names.get(modelId) ?? modelId;
  }, [catalogModels]);
  const filtering = Object.keys(modelFilter).length > 0;
  const searching = search.trim() !== "";

  const publicEvals = evals?.filter((item) => item.organization_id === null) ?? [];
  const organizationEvals =
    evals?.filter((item) => item.organization_id !== null) ?? [];
  const visible = (item: EvalSummary) =>
    evalMatchesModelFilter(item, modelFilter) && evalMatchesSearch(item, search);
  const visiblePublicEvals = publicEvals.filter(visible);
  const visibleOrganizationEvals = organizationEvals.filter(visible);
  const publicSourceGroups = groupPublicEvalsBySource(visiblePublicEvals);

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
            How models score, and what they cost, on public benchmarks and{" "}
            {ctx.currentOrg.name}'s own scorecards.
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
        <div className="space-y-6">
          <div className="flex flex-col gap-3 border-b border-border sm:flex-row sm:items-end sm:justify-between">
            <div className="flex items-end gap-6">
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
            <div className="mb-2 flex items-center gap-2 sm:flex-1 sm:justify-end">
              <ListSearchControl
                searchValue={search}
                onSearchChange={setSearch}
                searchPlaceholder="Search Evals"
                searchAriaLabel="Search Evals"
              />
              <EvalModelFilterDialog
                value={modelFilter}
                onChange={setModelFilter}
                groups={filterModelGroups}
                evals={evals ?? []}
              />
            </div>
          </div>
          {filtering ? (
            <ActiveModelFilter value={modelFilter} onChange={setModelFilter} />
          ) : null}
          {activeTab === "your" ? (
            visibleOrganizationEvals.length > 0 ? (
              <EvalGrid evals={visibleOrganizationEvals} modelLabel={modelLabel} />
            ) : organizationEvals.length > 0 ? (
              <NoMatches label="Your Evals" filtering={filtering} searching={searching} />
            ) : (
              <EmptyState />
            )
          ) : publicSourceGroups.length > 0 ? (
            <div className="space-y-8">
              {publicSourceGroups.map((group) => (
                <PublicEvalSourceSection
                  key={group.key}
                  group={group}
                  modelLabel={modelLabel}
                />
              ))}
            </div>
          ) : publicEvals.length > 0 && (filtering || searching) ? (
            <NoMatches label="Public Evals" filtering={filtering} searching={searching} />
          ) : (
            <Notice>No Public Evals are available yet.</Notice>
          )}
        </div>
      )}
    </div>
  );
}

function ActiveModelFilter({
  value,
  onChange,
}: {
  value: EvalModelFilter;
  onChange: (value: EvalModelFilter) => void;
}) {
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs">
      {Object.entries(value).map(([modelId, levels]) => (
        <span
          key={modelId}
          className="inline-flex min-w-0 max-w-full items-center border border-border"
        >
          <span className="min-w-0 truncate py-1 pl-2 text-foreground">
            {modelId}
          </span>
          {levels.length > 0 ? (
            <span className="shrink-0 py-1 pl-2 text-muted-foreground">
              {levels.map(thinkingLevelLabel).join(", ")}
            </span>
          ) : null}
          <button
            type="button"
            onClick={() => {
              const { [modelId]: _removed, ...rest } = value;
              onChange(rest);
            }}
            aria-label={`Remove ${modelId} From Filter`}
            className="ml-1 inline-flex size-6 shrink-0 items-center justify-center text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring"
          >
            <X className="size-3" aria-hidden="true" />
          </button>
        </span>
      ))}
      <button
        type="button"
        onClick={() => onChange({})}
        className="px-1 text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
      >
        Clear Filter
      </button>
    </div>
  );
}

function NoMatches({
  label,
  filtering,
  searching,
}: {
  label: string;
  filtering: boolean;
  searching: boolean;
}) {
  const conditions = [
    searching ? "match the search" : null,
    filtering ? "score every selected model at the selected thinking levels" : null,
  ].filter(Boolean);
  return <Notice>{`No ${label} ${conditions.join(" and ")}.`}</Notice>;
}

function Notice({ children }: { children: string }) {
  return (
    <div className="border border-border bg-muted/20 p-4 text-sm text-muted-foreground">
      {children}
    </div>
  );
}

function PublicEvalSourceSection({
  group,
  modelLabel,
}: {
  group: EvalSourceGroup;
  modelLabel: ModelLabel;
}) {
  return (
    <section aria-label={group.label} className="space-y-3">
      <div className="flex items-baseline gap-3">
        <h2 className="text-sm font-medium">{group.label}</h2>
        <span className="text-xs uppercase tracking-widest text-muted-foreground">
          {group.items.length} {group.items.length === 1 ? "Eval" : "Evals"}
        </span>
        {group.homepageUrl && group.homepageHost ? (
          <a
            href={group.homepageUrl}
            target="_blank"
            rel="noreferrer"
            aria-label={`Open the ${group.label} Website`}
            className="ml-auto inline-flex items-center gap-1.5 text-xs text-muted-foreground hover:text-brand"
          >
            {group.homepageHost}
            <ExternalLink className="h-3 w-3" />
          </a>
        ) : null}
      </div>
      <EvalGrid evals={group.items} modelLabel={modelLabel} />
    </section>
  );
}

function EvalGrid({
  evals,
  modelLabel,
}: {
  evals: EvalSummary[];
  modelLabel: ModelLabel;
}) {
  return (
    <div className="grid grid-cols-1 gap-3 md:grid-cols-2 2xl:grid-cols-3">
      {evals.map((item) => (
        <EvalCard key={item.id} item={item} modelLabel={modelLabel} />
      ))}
    </div>
  );
}

/**
 * One scorecard: its name, then its cheapest and best-scoring models, so the grid
 * compares evals at a glance. Every card has the same shape.
 */
function EvalCard({
  item,
  modelLabel,
}: {
  item: EvalSummary;
  modelLabel: ModelLabel;
}) {
  return (
    <Link
      to={`/evals/${item.id}`}
      aria-label={`Open ${item.name}`}
      className="group flex flex-col gap-3 border border-border bg-card px-4 pb-2.5 pt-4 transition-colors hover:border-brand-dark focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
    >
      <h3 className="truncate text-sm font-medium transition-colors group-hover:text-brand">
        {item.name}
      </h3>
      <ul className="flex min-h-[2.75rem] flex-col justify-end gap-1.5 text-xs">
        {item.picks.length === 0 ? (
          <li className="text-muted-foreground">No Scores Yet</li>
        ) : (
          item.picks.map((pick) => (
            <li key={pick.roles.join()} className="flex items-baseline gap-2">
              <span className="w-28 shrink-0 text-[10px] uppercase tracking-widest text-muted-foreground">
                {pickLabel(pick)}
              </span>
              <span
                aria-hidden="true"
                className="size-1.5 shrink-0 self-center"
                style={{ background: modelVendor(pick.model_id).color }}
              />
              <span className="min-w-0 flex-1 truncate">
                {modelLabel(pick.model_id)}
                {pick.thinking_level ? (
                  <span className="text-muted-foreground">
                    {" "}
                    {thinkingLevelLabel(pick.thinking_level)}
                  </span>
                ) : null}
              </span>
              <span className="shrink-0 tabular-nums">
                {formatResultScore(pick.score)}
              </span>
              <span className="w-14 shrink-0 text-right tabular-nums text-muted-foreground">
                {pick.cost_per_task_usd === null
                  ? "—"
                  : formatCost(pick.cost_per_task_usd)}
              </span>
            </li>
          ))
        )}
      </ul>
      <div className="-mx-4 mt-auto flex items-center justify-between gap-3 border-t border-border px-4 pt-2.5 text-[10px] uppercase tracking-widest text-muted-foreground">
        <span>
          {item.models.length} {item.models.length === 1 ? "Model" : "Models"}
        </span>
        <span>Updated {formatDate(item.updated_at)}</span>
      </div>
    </Link>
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
