import { useEffect, useMemo, useState } from "react";
import { Link, useOutletContext } from "react-router-dom";
import { Plus } from "lucide-react";

import {
  ListSearchSortControls,
  NoSearchResults,
} from "@/components/ListSearchSortControls";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { listRouters, type Router as ModelRouter } from "@/lib/auth";
import { errorMessage, formatDate } from "@/lib/utils";
import type { AppContext } from "@/routes/AppLayout";
import { providerLabel } from "@/routes/routerModels";

const SORT_OPTIONS = [
  { value: "newest", label: "Newest First" },
  { value: "oldest", label: "Oldest First" },
  { value: "updated-desc", label: "Recently Updated" },
  { value: "updated-asc", label: "Least Recently Updated" },
  { value: "name-asc", label: "Name A–Z" },
  { value: "name-desc", label: "Name Z–A" },
] as const;
type SortOption = (typeof SORT_OPTIONS)[number]["value"];

export default function Router() {
  const ctx = useOutletContext<AppContext>();
  const [routers, setRouters] = useState<ModelRouter[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [sortBy, setSortBy] = useState<SortOption>("newest");

  useEffect(() => {
    let cancelled = false;
    listRouters(ctx.currentOrg.id)
      .then((items) => {
        if (!cancelled) setRouters(items);
      })
      .catch((e) => {
        if (!cancelled) setError(errorMessage(e));
      });
    return () => {
      cancelled = true;
    };
  }, [ctx.currentOrg.id]);

  const visibleRouters = useMemo(() => {
    if (!routers) return [];

    const query = searchQuery.trim().toLowerCase();
    const filtered = query
      ? routers.filter((router) => routerMatchesQuery(router, query))
      : routers;

    return [...filtered].sort((a, b) => compareRouters(a, b, sortBy));
  }, [routers, searchQuery, sortBy]);

  return (
    <div className="px-6 py-6">
      <div className="mb-6 flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <h1 className="text-xl font-medium">Routers</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Model routers for {ctx.currentOrg.name}.
          </p>
        </div>
        {routers && routers.length > 0 ? (
          <Button
            asChild
            type="button"
            variant="outline"
            size="sm"
            className="w-fit shrink-0 bg-white text-black hover:bg-white/90"
          >
            <Link to="/routers/new">
              <Plus className="mr-1 h-4 w-4" />
              Create Router
            </Link>
          </Button>
        ) : null}
      </div>

      {error && (
        <div className="mb-6 border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {error}
        </div>
      )}

      {routers === null && !error ? (
        <div className="text-sm text-muted-foreground" aria-live="polite">
          Loading Routers…
        </div>
      ) : routers && routers.length === 0 ? (
        <EmptyState />
      ) : routers ? (
        <>
          <ListSearchSortControls
            searchValue={searchQuery}
            onSearchChange={setSearchQuery}
            searchPlaceholder="Search Routers…"
            searchAriaLabel="Search Routers"
            sortValue={sortBy}
            onSortChange={setSortBy}
            sortOptions={SORT_OPTIONS}
            sortAriaLabel="Sort Routers"
          />

          {visibleRouters.length === 0 ? (
            <NoSearchResults
              title="No Routers Found"
              description="Try another search term or clear the search to see all routers."
              onClear={() => setSearchQuery("")}
            />
          ) : (
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              {visibleRouters.map((router) => (
                <Card
                  key={router.id}
                  className="group relative transition-colors hover:border-brand-dark hover:[&_[data-card-title]]:text-brand-dark"
                >
                  <Link
                    to={`/routers/${router.id}`}
                    aria-label={`Open ${router.name}`}
                    className="absolute inset-0 z-0 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                  />
                  <CardHeader className="pointer-events-none relative z-10 flex min-w-0 flex-col gap-1.5 space-y-0">
                    <CardTitle data-card-title className="truncate">
                      {router.name}
                    </CardTitle>
                    <CardDescription>
                      Created {formatDate(router.created_at)}
                    </CardDescription>
                  </CardHeader>
                  <CardContent className="pointer-events-none relative z-10 flex flex-col gap-1 text-xs leading-4 text-muted-foreground">
                    <div className="flex min-w-0 items-center gap-1.5">
                      <span className="shrink-0 uppercase tracking-widest">ID</span>
                      <code className="min-w-0 truncate text-foreground">
                        {router.id}
                      </code>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <span className="uppercase tracking-widest">Models</span>
                      <span className="text-foreground">
                        {router.enabled_models.length}
                      </span>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <span className="uppercase tracking-widest">Evals</span>
                      <span className="text-foreground">
                        {router.evals.length}
                      </span>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <span className="uppercase tracking-widest">Pairs</span>
                      <span className="text-foreground">
                        {Object.values(router.model_thinking_levels).reduce(
                          (count, levels) => count + levels.length,
                          0,
                        )}
                      </span>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="uppercase tracking-widest">Providers</span>
                      {router.providers.length > 0 ? (
                        router.providers.map((provider) => (
                          <span
                            key={provider}
                            className="inline-flex h-[18px] items-center rounded border border-border bg-muted/40 px-2 text-[11px] leading-none text-foreground"
                          >
                            {providerLabel(provider)} ·{" "}
                            {providerKeySourceLabel(
                              router.provider_key_sources[provider]
                            )}
                          </span>
                        ))
                      ) : (
                        <span className="text-foreground">None</span>
                      )}
                    </div>
                  </CardContent>
                </Card>
              ))}
            </div>
          )}
        </>
      ) : null}
    </div>
  );
}

function EmptyState() {
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-col gap-4 border border-border bg-card p-4">
        <div className="space-y-1">
          <h3 className="text-sm font-medium">No Routers Yet</h3>
          <p className="text-sm text-muted-foreground">
            Create a model router to expose an OpenAI-compatible endpoint,
            choose the models it can use, and configure provider keys.
          </p>
        </div>
        <Button asChild type="button" size="sm" className="w-fit shrink-0">
          <Link to="/routers/new">
            <Plus className="mr-1 h-4 w-4" />
            Create Router
          </Link>
        </Button>
      </div>
    </div>
  );
}

function routerMatchesQuery(router: ModelRouter, query: string): boolean {
  const providerTerms = router.providers.flatMap((provider) => [
    provider,
    providerLabel(provider),
    providerKeySourceLabel(router.provider_key_sources[provider]),
  ]);
  const evalTerms = router.evals.flatMap((evalCard) => [
    evalCard.name,
    String(evalCard.min_score),
    String(evalCard.max_score),
    evalCard.source_kind,
    evalCard.visibility,
  ]);

  return [
    router.name,
    router.id,
    String(router.enabled_models.length),
    String(router.evals.length),
    ...Object.values(router.model_thinking_levels).flat(),
    ...router.enabled_models,
    ...providerTerms,
    ...evalTerms,
  ].some((term) => term.toLowerCase().includes(query));
}

function compareRouters(
  a: ModelRouter,
  b: ModelRouter,
  sortBy: SortOption
): number {
  switch (sortBy) {
    case "updated-asc":
      return compareTime(a.updated_at, b.updated_at) || compareNames(a, b);
    case "newest":
      return compareTime(b.created_at, a.created_at) || compareNames(a, b);
    case "oldest":
      return compareTime(a.created_at, b.created_at) || compareNames(a, b);
    case "name-asc":
      return compareNames(a, b);
    case "name-desc":
      return compareNames(b, a);
    case "updated-desc":
    default:
      return compareTime(b.updated_at, a.updated_at) || compareNames(a, b);
  }
}

function compareNames(a: ModelRouter, b: ModelRouter): number {
  return a.name.localeCompare(b.name, undefined, { sensitivity: "base" });
}

function compareTime(leftIso: string, rightIso: string): number {
  return getTime(leftIso) - getTime(rightIso);
}

function providerKeySourceLabel(
  source: ModelRouter["provider_key_sources"][string] | undefined
): string {
  return source === "managed" ? "Managed" : "Your Key";
}

function getTime(iso: string): number {
  const time = new Date(iso).getTime();
  return Number.isNaN(time) ? 0 : time;
}
