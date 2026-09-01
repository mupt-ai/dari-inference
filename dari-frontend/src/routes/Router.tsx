import { useEffect, useMemo, useRef, useState } from "react";
import { Link, Navigate, useNavigate, useOutletContext } from "react-router-dom";
import {
  Activity as ActivityIcon,
  ArrowRight,
  BookOpen,
  Copy,
  GitBranch,
  Plus,
} from "lucide-react";
import { toast } from "sonner";

import {
  isOnboardingDismissed,
  markOnboardingDismissed,
  OnboardingWizard,
} from "@/components/onboarding/OnboardingWizard";

import {
  ListSearchControl,
  ListSearchSortControls,
  NoSearchResults,
} from "@/components/ListSearchSortControls";
import {
  RouterSectionTabs,
  type RouterSection,
} from "@/components/RouterSectionTabs";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import {
  createRouter,
  listPublishedRouterTemplates,
  listRouterModelCatalog,
  listRouters,
  type Router as ModelRouter,
  type RouterTemplate,
} from "@/lib/auth";
import {
  createRouterInputFromTemplate,
  templateMatchesQuery,
  templateRequiresCredentials,
} from "@/lib/routerTemplates";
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

export default function Router({
  section = "routers",
}: {
  section?: RouterSection;
}) {
  const ctx = useOutletContext<AppContext>();
  const navigate = useNavigate();
  const [routers, setRouters] = useState<ModelRouter[] | null>(null);
  const [routerActivity, setRouterActivity] =
    useState<RoutingActivityRouters | null>(null);
  const [routerActivityFailed, setRouterActivityFailed] = useState(false);
  const [templates, setTemplates] = useState<RouterTemplate[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [templatesError, setTemplatesError] = useState<string | null>(null);
  const [usingTemplateId, setUsingTemplateId] = useState<string | null>(null);
  const [useTemplateError, setUseTemplateError] = useState<string | null>(null);
  const templateUseRequest = useRef(0);
  const activeSectionRef = useRef(section);
  const [searchQuery, setSearchQuery] = useState("");
  const [sortBy, setSortBy] = useState<SortOption>("newest");
  const [onboardingOrgId, setOnboardingOrgId] = useState<string | null>(null);
  const [onboardingCloseRequests, setOnboardingCloseRequests] = useState(0);

  activeSectionRef.current = section;

  useEffect(() => {
    templateUseRequest.current += 1;
    setUsingTemplateId(null);
    setUseTemplateError(null);
  }, [ctx.currentOrg.id]);

  function handleOnboardingDismiss() {
    markOnboardingDismissed(ctx.currentOrg.id);
    setOnboardingOrgId(null);
  }

  useEffect(() => {
    return () => {
      templateUseRequest.current += 1;
    };
  }, []);

  useEffect(() => {
    if (section !== "routers") return;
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
  }, [ctx.currentOrg.id, ctx.currentOrg.role, ctx.routerListRevision, section]);

  useEffect(() => {
    if (section !== "routers" || ctx.currentOrg.role === "member") return;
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
  }, [ctx.currentOrg.id, ctx.currentOrg.role, ctx.routerListRevision, section]);

  useEffect(() => {
    if (section !== "templates") return;
    if (ctx.currentOrg.role === "member") {
      setTemplates([]);
      setTemplatesError(null);
      return;
    }
    let cancelled = false;
    setTemplates(null);
    setTemplatesError(null);
    listPublishedRouterTemplates(ctx.currentOrg.id)
      .then((items) => {
        if (!cancelled) setTemplates(items);
      })
      .catch((e) => {
        if (!cancelled) {
          setTemplates(null);
          setTemplatesError(errorMessage(e));
        }
      });
    return () => {
      cancelled = true;
    };
  }, [ctx.currentOrg.id, ctx.currentOrg.role, section]);

  async function handleUseTemplate(template: RouterTemplate) {
    const organizationId = ctx.currentOrg.id;
    const organizationName = ctx.currentOrg.name;
    const customizePath = `/routers/new?template=${encodeURIComponent(template.id)}`;
    const requestId = ++templateUseRequest.current;
    setUsingTemplateId(template.id);
    setUseTemplateError(null);
    try {
      const [currentTemplates, modelGroups] = await Promise.all([
        listPublishedRouterTemplates(organizationId),
        listRouterModelCatalog(organizationId),
      ]);
      if (templateUseRequest.current !== requestId) return;
      setTemplates(currentTemplates);
      const currentTemplate = currentTemplates.find(
        (item) => item.id === template.id,
      );
      if (!currentTemplate) {
        throw new Error("This router template is unavailable or unpublished.");
      }
      if (templateRequiresCredentials(currentTemplate, modelGroups)) {
        setUsingTemplateId(null);
        navigate(customizePath);
        return;
      }
      const router = await createRouter(
        organizationId,
        createRouterInputFromTemplate(currentTemplate),
      );
      ctx.onRouterCreated(organizationId, organizationName, router.name);
      if (templateUseRequest.current === requestId) {
        navigate(`/routers/${router.id}`);
      }
    } catch (e) {
      if (templateUseRequest.current === requestId) {
        setUsingTemplateId(null);
        if (activeSectionRef.current === "templates") {
          setUseTemplateError(errorMessage(e));
          return;
        }
      }
      toast.error("Router Creation Failed", {
        description: `Couldn’t create ${template.name} in ${organizationName}. ${errorMessage(e)}`,
      });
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

  if (section === "templates" && ctx.currentOrg.role === "member") {
    return <Navigate to="/routers" replace />;
  }

  return (
    <div className="px-6 py-6">
      <div className="mb-6 flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <h1 className="text-xl font-medium">Routers</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            {section === "routers"
              ? `Model routers for ${ctx.currentOrg.name}.`
              : "Start with a published Dari configuration, then customize your own copy."}
          </p>
        </div>
        {section === "routers" && routers && routers.length > 0 ? (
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

      {ctx.currentOrg.role !== "member" ? (
        <RouterSectionTabs activeSection={section} />
      ) : null}

      {section === "templates" ? (
        templatesError ? (
          <div className="mb-6 border border-destructive/50 bg-destructive/10 p-3 text-sm">
            Could Not Load Router Templates: {templatesError}
          </div>
        ) : (
          <>
            {useTemplateError ? (
              <div className="mb-6 border border-destructive/50 bg-destructive/10 p-3 text-sm">
                Could Not Use Router Template: {useTemplateError}
              </div>
            ) : null}
            <PublishedTemplates
              templates={templates}
              usingTemplateId={usingTemplateId}
              onUseTemplate={(template) => void handleUseTemplate(template)}
              onCopyAndCustomize={(template) =>
                navigate(
                  `/routers/new?template=${encodeURIComponent(template.id)}`,
                )
              }
            />
          </>
        )
      ) : (
        <>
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
              canBrowseTemplates={ctx.currentOrg.role !== "member"}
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
                    <RouterCard
                      key={router.id}
                      kind="router"
                      item={router}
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
            canBrowseTemplates={ctx.currentOrg.role !== "member"}
            canCreateKeys={ctx.currentOrg.role !== "member"}
            closeRequestCount={onboardingCloseRequests}
            onDismiss={handleOnboardingDismiss}
          />
        </>
      )}
    </div>
  );
}

type RouterCardProps =
  | {
      kind: "router";
      item: ModelRouter;
      activity: RoutingActivityRouterSummary | null;
      activityState: "loading" | "loaded" | "error";
      activityFromAt?: string;
      activityBucketSeconds?: number;
    }
  | {
      kind: "template";
      item: RouterTemplate;
      actionsDisabled: boolean;
      creating: boolean;
      onUseTemplate: () => void;
      onCopyAndCustomize: () => void;
    };

function RouterTemplateCardHeader({
  item,
  description,
}: {
  item: RouterTemplate;
  description: string;
}) {
  return (
    <header className="flex min-w-0 items-start gap-3 px-4 pb-2 pt-4">
      <span className="mt-px grid h-10 w-10 shrink-0 place-items-center border border-brand/40 bg-brand/10 text-brand">
        <GitBranch className="h-4 w-4" aria-hidden />
      </span>
      <div className="min-w-0 flex-1">
        <h2
          data-card-title
          className="truncate text-sm font-medium transition-colors"
        >
          {item.name}
        </h2>
        <p className="mt-1 min-h-10 line-clamp-2 text-xs leading-5 text-muted-foreground">
          {description}
        </p>
      </div>
    </header>
  );
}

function RouterTemplateCardMetadata({
  item,
  providers,
}: {
  item: RouterTemplate;
  providers: string[];
}) {
  const summaryItems = [
    { label: "Models", value: String(item.enabled_models.length) },
    { label: "Evals", value: String(item.eval_ids.length) },
    { label: "Strategy", value: routerStrategyLabel(item.routing_strategy) },
  ];

  return (
    <div className="border-y border-border px-4 py-3 text-xs">
      <dl className="grid grid-cols-[minmax(0,0.7fr)_minmax(0,0.7fr)_minmax(0,1.6fr)] gap-4">
        {summaryItems.map(({ label, value }) => (
          <div key={label} className="min-w-0">
            <dt className="text-[8px] uppercase tracking-widest text-muted-foreground">
              {label}
            </dt>
            <dd className="mt-1 truncate text-[11px] text-foreground">
              {value}
            </dd>
          </div>
        ))}
      </dl>
      <div className="mt-2 flex flex-wrap gap-1.5">
        {providers.length > 0 ? (
          providers.map((provider) => (
            <span
              key={provider}
              className="border border-border bg-background px-2 py-1 text-[9px] text-muted-foreground"
            >
              <span className="text-foreground">{providerLabel(provider)}</span>
              {" / "}
              {providerKeySourceLabel(item.provider_key_sources[provider])}
            </span>
          ))
        ) : (
          <span className="text-[9px] uppercase tracking-widest text-muted-foreground">
            No Providers
          </span>
        )}
      </div>
    </div>
  );
}

function RouterSignalCard({
  router,
  activity,
  activityState,
  activityFromAt,
  activityBucketSeconds,
}: {
  router: ModelRouter;
  activity: RoutingActivityRouterSummary | null;
  activityState: "loading" | "loaded" | "error";
  activityFromAt?: string;
  activityBucketSeconds?: number;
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

function RouterTemplateActions({
  disabled,
  creating,
  onUseTemplate,
  onCopyAndCustomize,
}: {
  disabled: boolean;
  creating: boolean;
  onUseTemplate: () => void;
  onCopyAndCustomize: () => void;
}) {
  return (
    <footer className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
      <Button
        type="button"
        size="sm"
        disabled={disabled}
        onClick={onUseTemplate}
      >
        {creating ? "Creating…" : "Use Template"}
        {!creating ? <ArrowRight className="ml-1.5 h-3.5 w-3.5" /> : null}
      </Button>
      <Button
        type="button"
        variant="outline"
        size="sm"
        disabled={disabled}
        onClick={onCopyAndCustomize}
      >
        <Copy className="mr-1 h-4 w-4" />
        Copy &amp; Customize
      </Button>
    </footer>
  );
}

function RouterCard(props: RouterCardProps) {
  if (props.kind === "router") {
    return (
      <RouterSignalCard
        router={props.item}
        activity={props.activity}
        activityState={props.activityState}
        activityFromAt={props.activityFromAt}
        activityBucketSeconds={props.activityBucketSeconds}
      />
    );
  }

  const providers = Object.keys(props.item.provider_key_sources);
  const description = props.item.description ?? "A Dari router starting point.";

  return (
    <Card className="group overflow-hidden transition-colors hover:border-brand-dark hover:[&_[data-card-title]]:text-brand-dark">
      <RouterTemplateCardHeader item={props.item} description={description} />
      <RouterTemplateCardMetadata item={props.item} providers={providers} />
      <RouterTemplateActions
        disabled={props.actionsDisabled}
        creating={props.creating}
        onUseTemplate={props.onUseTemplate}
        onCopyAndCustomize={props.onCopyAndCustomize}
      />
    </Card>
  );
}

function PublishedTemplates({
  templates,
  usingTemplateId,
  onUseTemplate,
  onCopyAndCustomize,
}: {
  templates: RouterTemplate[] | null;
  usingTemplateId: string | null;
  onUseTemplate: (template: RouterTemplate) => void;
  onCopyAndCustomize: (template: RouterTemplate) => void;
}) {
  const [searchQuery, setSearchQuery] = useState("");
  const visibleTemplates = useMemo(
    () =>
      templates?.filter((template) =>
        templateMatchesQuery(template, searchQuery),
      ) ?? [],
    [searchQuery, templates],
  );

  if (templates === null) {
    return (
      <p className="mb-6 text-sm text-muted-foreground" aria-live="polite">
        Loading Router Templates…
      </p>
    );
  }
  if (templates.length === 0) {
    return (
      <div className="border border-border bg-card p-4">
        <h2 className="text-sm font-medium">No Router Templates Available</h2>
        <p className="mt-1 text-sm text-muted-foreground">
          Published Dari router configurations will appear here.
        </p>
      </div>
    );
  }

  const searchControl = (
    <div className="mb-4">
      <ListSearchControl
        searchValue={searchQuery}
        onSearchChange={setSearchQuery}
        searchPlaceholder="Search Templates…"
        searchAriaLabel="Search Templates"
      />
    </div>
  );

  if (visibleTemplates.length === 0) {
    return (
      <section aria-label="Router Templates">
        {searchControl}
        <NoSearchResults
          title="No Templates Found"
          description="Try another search term or clear the search to see all templates."
          onClear={() => setSearchQuery("")}
        />
      </section>
    );
  }

  return (
    <section aria-label="Router Templates">
      {searchControl}
      <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-2">
        {visibleTemplates.map((template) => (
          <RouterCard
            key={template.id}
            kind="template"
            item={template}
            actionsDisabled={usingTemplateId !== null}
            creating={usingTemplateId === template.id}
            onUseTemplate={() => onUseTemplate(template)}
            onCopyAndCustomize={() => onCopyAndCustomize(template)}
          />
        ))}
      </div>
    </section>
  );
}

function EmptyState({
  canBrowseTemplates,
  onOpenGuide,
}: {
  canBrowseTemplates: boolean;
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
          {canBrowseTemplates ? (
            <Button
              asChild
              type="button"
              variant="outline"
              size="sm"
              className="w-fit shrink-0"
            >
              <Link to="/routers/templates">
                <Copy className="mr-1 h-4 w-4" />
                Browse Templates
              </Link>
            </Button>
          ) : null}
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
  const evalTerms = router.evals.flatMap((evalCard) => [
    evalCard.name,
    String(evalCard.min_score),
    String(evalCard.max_score),
  ]);

  return [
    router.name,
    router.id,
    router.routing_strategy,
    routerStrategyLabel(router.routing_strategy),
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
