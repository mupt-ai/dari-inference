import { useEffect, useMemo, useState } from "react";
import { Link, useOutletContext } from "react-router-dom";
import {
  Activity as ActivityIcon,
  ArrowRight,
  BookOpen,
  Plus,
  X,
} from "lucide-react";

import {
  isOnboardingDismissed,
  markOnboardingDismissed,
  OnboardingWizard,
} from "@/components/onboarding/OnboardingWizard";

import {
  ListSearchSortControls,
  NoSearchResults,
} from "@/components/ListSearchSortControls";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  assignRouterCodingAgent,
  listRouters,
  type CodingAgent,
  type Router as ModelRouter,
} from "@/lib/auth";
import { CODING_AGENTS, routerCodingAgents } from "@/lib/routerCodingAgents";
import {
  formatRouterMessageCount,
  formatRouterUsd,
  hasRouterActivity,
  ROUTER_CARD_BUCKET_SECONDS,
  routerCardActivityRange,
  routerMessageVolumeBuckets,
} from "@/lib/routerCardActivity";
import {
  getRoutingActivityRouters,
  type RoutingActivityRouterSummary,
  type RoutingActivityRouters,
} from "@/lib/routingActivity";
import { ROUTING_ACTIVITY_SOURCE_PROTOCOLS } from "@/lib/routingActivitySources";
import { cn, errorMessage } from "@/lib/utils";
import type { AppContext } from "@/routes/AppLayout";
import {
  formatPercent,
  savingsRate,
} from "@/routes/observability/activityMetrics";
import { providerLabel, routerStrategyLabel } from "@/routes/routerModels";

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
  const [routerActivity, setRouterActivity] =
    useState<RoutingActivityRouters | null>(null);
  const [routerActivityFailed, setRouterActivityFailed] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [sortBy, setSortBy] = useState<SortOption>("newest");
  const [onboardingOrgId, setOnboardingOrgId] = useState<string | null>(null);
  const [onboardingCloseRequests, setOnboardingCloseRequests] = useState(0);

  function handleOnboardingDismiss() {
    markOnboardingDismissed(ctx.currentOrg.id);
    setOnboardingOrgId(null);
  }

  useEffect(() => {
    let cancelled = false;
    setRouters(null);
    setError(null);
    listRouters(ctx.currentOrg.id)
      .then((items) => {
        if (cancelled) return;
        setRouters(items);
        if (items.length > 1) {
          // Ask the wizard to close through its unsaved-key guard rather
          // than force-closing over a freshly minted, uncopied key.
          setOnboardingCloseRequests((count) => count + 1);
        } else if (!isOnboardingDismissed(ctx.currentOrg.id)) {
          setOnboardingOrgId(ctx.currentOrg.id);
        }
      })
      .catch((e) => {
        if (cancelled) return;
        setError(errorMessage(e));
        // Members can't list routers (admin-gated); the wizard is still
        // their onboarding path for getting a key and sending requests.
        if (
          ctx.currentOrg.role === "member" &&
          !isOnboardingDismissed(ctx.currentOrg.id)
        ) {
          setOnboardingOrgId(ctx.currentOrg.id);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [ctx.currentOrg.id, ctx.currentOrg.role]);

  useEffect(() => {
    if (ctx.currentOrg.role === "member") return;
    let cancelled = false;
    const controller = new AbortController();
    const range = routerCardActivityRange();
    setRouterActivity(null);
    setRouterActivityFailed(false);
    getRoutingActivityRouters(
      ctx.currentOrg.id,
      {
        ...range,
        bucketSeconds: ROUTER_CARD_BUCKET_SECONDS,
        sourceProtocols: [...ROUTING_ACTIVITY_SOURCE_PROTOCOLS],
      },
      controller.signal,
    )
      .then((activity) => {
        if (!cancelled) setRouterActivity(activity);
      })
      .catch(() => {
        if (cancelled || controller.signal.aborted) return;
        setRouterActivityFailed(true);
      });
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [ctx.currentOrg.id, ctx.currentOrg.role]);

  async function handleAssignCodingAgent(
    routerId: string,
    codingAgent: CodingAgent,
  ) {
    try {
      await assignRouterCodingAgent(ctx.currentOrg.id, routerId, codingAgent);
      setRouters(await listRouters(ctx.currentOrg.id));
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  const visibleRouters = useMemo(() => {
    if (!routers) return [];

    const query = searchQuery.trim().toLowerCase();
    const filtered = query
      ? routers.filter((router) => routerMatchesQuery(router, query))
      : routers;

    return [...filtered].sort((a, b) => compareRouters(a, b, sortBy));
  }, [routers, searchQuery, sortBy]);
  const routerActivityById = useMemo(
    () => new Map(routerActivity?.routers.map((item) => [item.router_id, item])),
    [routerActivity],
  );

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

      {error ? (
        <div className="mb-6 border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {error}
        </div>
      ) : null}
      {routers === null && !error ? (
        <div className="text-sm text-muted-foreground" aria-live="polite">
          Loading Routers…
        </div>
      ) : routers && routers.length === 0 ? (
        <EmptyState
          onOpenGuide={() => setOnboardingOrgId(ctx.currentOrg.id)}
        />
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
                <RouterSignalCard
                  key={router.id}
                  router={router}
                  activity={routerActivityById.get(router.id) ?? null}
                  activityState={
                    routerActivityFailed
                      ? "error"
                      : routerActivity
                        ? "loaded"
                        : "loading"
                  }
                  activityFromAt={routerActivity?.from_at}
                  activityBucketSeconds={routerActivity?.bucket_seconds}
                  routers={routers}
                  onAssignCodingAgent={handleAssignCodingAgent}
                />
              ))}
            </div>
          )}
        </>
      ) : null}
      <OnboardingWizard
        key={ctx.currentOrg.id}
        open={onboardingOrgId === ctx.currentOrg.id}
        organizationId={ctx.currentOrg.id}
        canCreateKeys={ctx.currentOrg.role !== "member"}
        closeRequestCount={onboardingCloseRequests}
        onDismiss={handleOnboardingDismiss}
      />
    </div>
  );
}

function RouterAgentPills({
  router,
  routers,
  onAssign,
}: {
  router: ModelRouter;
  routers: readonly ModelRouter[];
  onAssign: (routerId: string, codingAgent: CodingAgent) => void;
}) {
  const agents = routerCodingAgents(router, routers);
  const defaultRouter = routers.find((candidate) => candidate.is_default);
  const addable = CODING_AGENTS.filter(
    (agent) => !agents.some((candidate) => candidate.value === agent.value),
  );
  // The default router serves every agent assigned nowhere, so its agents have
  // no X; elsewhere the X moves the agent back to the default router.
  const removable = !router.is_default && defaultRouter !== undefined;

  return (
    <ul
      aria-label={`${router.name} Coding Agents`}
      className="pointer-events-auto mt-2 flex flex-wrap items-center gap-1.5"
    >
      {agents.map((agent) => (
        <li
          key={agent.value}
          className={cn(
            "inline-flex h-5 items-center gap-0.5 rounded-full border border-border pl-2 text-[10px] text-muted-foreground",
            removable ? "pr-0.5" : "pr-2",
          )}
        >
          {agent.label}
          {removable ? (
            <button
              type="button"
              onClick={() => onAssign(defaultRouter.id, agent.value)}
              aria-label={`Move ${agent.label} to the default router`}
              title="Move to the default router"
              className="inline-flex size-4 items-center justify-center rounded-full hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
            >
              <X className="size-2.5" />
            </button>
          ) : null}
        </li>
      ))}
      {addable.length > 0 ? (
        <li>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                aria-label={`Assign a coding agent to ${router.name}`}
                className="inline-flex h-5 items-center gap-0.5 rounded-full border border-dashed border-border px-2 text-[10px] text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                <Plus className="size-2.5" />
                Agent
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start">
              {addable.map((agent) => (
                <DropdownMenuItem
                  key={agent.value}
                  onSelect={() => onAssign(router.id, agent.value)}
                >
                  {agent.label}
                </DropdownMenuItem>
              ))}
            </DropdownMenuContent>
          </DropdownMenu>
        </li>
      ) : null}
    </ul>
  );
}

function RouterSignalCard({
  router,
  activity,
  activityState,
  activityFromAt,
  activityBucketSeconds,
  routers,
  onAssignCodingAgent,
}: {
  router: ModelRouter;
  activity: RoutingActivityRouterSummary | null;
  activityState: "loading" | "loaded" | "error";
  activityFromAt?: string;
  activityBucketSeconds?: number;
  routers: readonly ModelRouter[];
  onAssignCodingAgent: (routerId: string, codingAgent: CodingAgent) => void;
}) {
  const volume =
    activity && activityFromAt && activityBucketSeconds
      ? routerMessageVolumeBuckets(
          activity,
          activityFromAt,
          activityBucketSeconds,
        )
      : Array<number>(24).fill(0);
  const maxVolume = Math.max(1, ...volume);
  const failedRequests = activity
    ? activity.provider_error_requests +
      activity.selector_error_requests +
      activity.aborted_requests
    : 0;
  const hasActivity = hasRouterActivity(activity);
  const providerSpend = Number(activity?.provider_spend_usd ?? 0);
  const estimatedSavings =
    activity?.savings_vs_most_expensive_usd == null
      ? null
      : Number(activity.savings_vs_most_expensive_usd);
  const estimatedSavingsRate = savingsRate(providerSpend, estimatedSavings);

  return (
    <Card className="group relative flex min-h-[320px] flex-col overflow-hidden transition-colors hover:border-brand-dark hover:[&_[data-card-title]]:text-brand-dark">
      <Link
        to={`/routers/${router.id}`}
        aria-label={`Open ${router.name}`}
        className="absolute inset-0 z-10 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
      />
      <div className="pointer-events-none relative z-20 flex flex-1 flex-col">
        <header className="flex min-w-0 items-center gap-3 border-b border-border p-4">
          <span className="grid h-9 w-9 shrink-0 place-items-center border border-brand/40 bg-brand/10 text-brand">
            <ActivityIcon className="h-4 w-4" aria-hidden />
          </span>
          <div className="min-w-0">
            <span className="block truncate text-[9px] uppercase tracking-widest text-muted-foreground">
              {router.is_default
                ? "Default Router"
                : `${routerStrategyLabel(router.routing_strategy)} Router`}
            </span>
            <h3
              data-card-title
              className="mt-1 truncate text-sm font-medium transition-colors"
            >
              {router.name}
            </h3>
            <RouterAgentPills
              router={router}
              routers={routers}
              onAssign={onAssignCodingAgent}
            />
          </div>
          <span className="ml-auto shrink-0 text-[9px] text-muted-foreground">
            24H
          </span>
        </header>

        <dl className="grid grid-cols-2 border-b border-border sm:grid-cols-3">
          <RouterSignalMetric
            label="Messages"
            value={
              activityState === "loaded"
                ? formatRouterMessageCount(activity?.messages_sent ?? 0)
                : "—"
            }
            detail={
              hasActivity ? "Last 24 hours" : activityDetail(activityState)
            }
          />
          <RouterSignalMetric
            label="Estimated Savings"
            value={
              activityState === "loaded" && estimatedSavingsRate !== null
                ? formatPercent(estimatedSavingsRate)
                : "—"
            }
            detail={
              hasActivity
                ? estimatedSavingsRate !== null
                  ? "Vs most expensive enabled model"
                  : "Estimate unavailable"
                : activityDetail(activityState)
            }
          />
          <RouterSignalMetric
            className="col-span-2 border-t border-border sm:col-span-1 sm:border-t-0"
            label="Overall Cost"
            value={
              activityState === "loaded" &&
              activity?.provider_spend_usd != null
                ? formatRouterUsd(activity.provider_spend_usd)
                : "—"
            }
            detail={
              hasActivity
                ? activity?.provider_spend_usd != null
                  ? "Last 24 hours"
                  : "Cost unavailable"
                : activityDetail(activityState)
            }
          />
        </dl>

        <div className="flex flex-1 flex-col px-4 pb-3 pt-4">
          <div className="mb-2 flex items-center justify-between text-[8px] uppercase tracking-widest text-muted-foreground">
            <span>Messages Sent</span>
            <span>24h Ago → Now</span>
          </div>
          <svg
            viewBox="0 0 240 50"
            preserveAspectRatio="none"
            className="min-h-16 w-full flex-1"
            role="img"
            aria-label="Messages sent over the last 24 hours"
          >
            <path
              d="M0 16H240M0 32H240M0 48H240"
              className="stroke-border"
              strokeWidth="1"
              vectorEffect="non-scaling-stroke"
            />
            {volume.map((messages, index) => {
              const height = messages
                ? Math.max(3, Math.round((messages / maxVolume) * 42))
                : 2;
              return (
                <rect
                  key={index}
                  x={index * 10 + 1}
                  y={48 - height}
                  width="7"
                  height={height}
                  className={cn(
                    "fill-muted-foreground/30",
                    messages > 0 && index >= volume.length - 5 && "fill-brand/70",
                  )}
                />
              );
            })}
          </svg>
        </div>

        <footer className="flex min-h-11 items-center gap-2 border-t border-border px-4 text-[9px]">
          <span
            className={cn(
              "h-1.5 w-1.5 bg-brand",
              activityState === "error" && "bg-destructive",
            )}
            aria-hidden
          />
          <span className="text-muted-foreground">
            {activityHealthLabel(activityState, hasActivity, failedRequests)}
          </span>
          <span className="ml-auto flex items-center gap-1.5 text-foreground">
            Open Router
            <ArrowRight className="h-3 w-3 text-brand" aria-hidden />
          </span>
        </footer>
      </div>
    </Card>
  );
}

function RouterSignalMetric({
  label,
  value,
  detail,
  className,
}: {
  label: string;
  value: string;
  detail: string;
  className?: string;
}) {
  return (
    <div
      className={cn(
        "min-w-0 border-r border-border p-4 even:border-r-0 sm:even:border-r sm:last:border-r-0",
        className,
      )}
    >
      <dt className="text-[8px] uppercase tracking-widest text-muted-foreground">
        {label}
      </dt>
      <dd className="mt-2 truncate text-xl font-medium tracking-tight text-foreground">
        {value}
      </dd>
      <dd className="mt-1 truncate text-[8px] text-muted-foreground">
        {detail}
      </dd>
    </div>
  );
}

function activityDetail(state: "loading" | "loaded" | "error"): string {
  if (state === "loading") return "Loading activity…";
  if (state === "error") return "Activity unavailable";
  return "No recent traffic";
}

function activityHealthLabel(
  state: "loading" | "loaded" | "error",
  hasActivity: boolean,
  failedRequests: number,
): string {
  if (state === "loading") return "Loading activity…";
  if (state === "error") return "Activity unavailable";
  if (!hasActivity) return "No requests in the last 24 hours";
  if (failedRequests === 0) return "All systems nominal";
  return `${failedRequests} non-completed ${failedRequests === 1 ? "request" : "requests"}`;
}

function EmptyState({
  onOpenGuide,
}: {
  onOpenGuide: () => void;
}) {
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
        <div className="flex flex-wrap gap-2">
          <Button asChild type="button" size="sm" className="w-fit shrink-0">
            <Link to="/routers/new">
              <Plus className="mr-1 h-4 w-4" />
              Create Router
            </Link>
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="w-fit shrink-0"
            onClick={onOpenGuide}
          >
            <BookOpen className="mr-1 h-4 w-4" />
            Setup Guide
          </Button>
        </div>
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
  return [
    router.name,
    router.id,
    router.routing_strategy,
    routerStrategyLabel(router.routing_strategy),
    String(router.enabled_models.length),
    ...Object.values(router.model_thinking_levels).flat(),
    ...router.enabled_models,
    ...providerTerms,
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
