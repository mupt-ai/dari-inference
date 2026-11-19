import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useOutletContext } from "react-router-dom";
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
} from "@/components/onboarding/onboardingStorage";
import { ExperimentalRouters } from "@/components/ExperimentalRouters";
import { SetupGuide } from "@/components/onboarding/SetupGuide";

import {
  ListSearchSortControls,
  NoSearchResults,
} from "@/components/ListSearchSortControls";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Input } from "@/components/ui/input";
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
import {
  experimentCommand,
  listExperimentalRouters,
  publishExperimentalRouter,
  unpublishExperimentalRouter,
  type ExperimentalRouter,
} from "@/lib/experimentalRouters";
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
import { applyRouterSpecYaml } from "@/lib/routerSpecs";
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
  const navigate = useNavigate();
  const [importError, setImportError] = useState<string | null>(null);
  const [importing, setImporting] = useState(false);

  // Applies a router spec file: updates the router with its name, or
  // creates one, then opens it.
  async function importSpec(file: File) {
    setImporting(true);
    setImportError(null);
    try {
      const applied = await applyRouterSpecYaml(ctx.currentOrg.id, await file.text());
      navigate(`/routers/${applied.id}`);
    } catch (e) {
      setImportError(errorMessage(e));
      setImporting(false);
    }
  }
  const [routers, setRouters] = useState<ModelRouter[] | null>(null);
  const [routerActivity, setRouterActivity] =
    useState<RoutingActivityRouters | null>(null);
  const [routerActivityFailed, setRouterActivityFailed] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [sortBy, setSortBy] = useState<SortOption>("newest");
  const [onboardingOrgId, setOnboardingOrgId] = useState<string | null>(null);
  // Null until this org's templates load, so no card offers Publish for a
  // router that may already be published.
  const [templates, setTemplates] = useState<ExperimentalRouter[] | null>(
    null,
  );
  const [templatesError, setTemplatesError] = useState<string | null>(null);
  const [templatesLoad, setTemplatesLoad] = useState(0);
  const [tab, setTab] = useState<"routers" | "templates">("routers");
  // The router being published, and the template name it gets.
  const [publishing, setPublishing] = useState<ModelRouter | null>(null);
  const [templateName, setTemplateName] = useState("");
  const [templateDescription, setTemplateDescription] = useState("");
  const [publishError, setPublishError] = useState<string | null>(null);
  const [publishBusy, setPublishBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setTemplates(null);
    setTemplatesError(null);
    listExperimentalRouters(ctx.currentOrg.id)
      .then((items) => {
        if (!cancelled) setTemplates(items);
      })
      .catch((e) => {
        if (!cancelled) setTemplatesError(errorMessage(e));
      });
    return () => {
      cancelled = true;
    };
  }, [ctx.currentOrg.id, templatesLoad]);

  // Publishing asks for the template name; unpublishing takes it back.
  const toggleTemplate = async (router: ModelRouter) => {
    if (!templates) return;
    setError(null);
    const published = templates.find(
      (item) => item.yours && item.source_router_id === router.id,
    );
    if (!published) {
      setPublishError(null);
      setTemplateName(templateSlug(router.name));
      setTemplateDescription("");
      setPublishing(router);
      return;
    }
    try {
      await unpublishExperimentalRouter(ctx.currentOrg.id, published.flag);
      setTemplates(await listExperimentalRouters(ctx.currentOrg.id));
    } catch (e) {
      setError(errorMessage(e));
    }
  };

  const publish = async () => {
    if (!publishing) return;
    setPublishBusy(true);
    setPublishError(null);
    try {
      await publishExperimentalRouter(ctx.currentOrg.id, {
        source_router_id: publishing.id,
        flag: templateName.trim().replace(/^-+/, ""),
        description: templateDescription.trim() || undefined,
        allow_byok: true,
        allow_managed: true,
      });
      setTemplates(await listExperimentalRouters(ctx.currentOrg.id));
      setPublishing(null);
    } catch (e) {
      setPublishError(errorMessage(e));
    } finally {
      setPublishBusy(false);
    }
  };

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
          setOnboardingOrgId(null);
        } else if (!isOnboardingDismissed(ctx.currentOrg.id)) {
          setOnboardingOrgId(ctx.currentOrg.id);
        }
      })
      .catch((e) => {
        if (cancelled) return;
        setError(errorMessage(e));
        // Members can't list routers (admin-gated); the setup guide still
        // shows them how to run an agent.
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
      <div className="mb-6 flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <h1 className="text-xl font-medium">Routers</h1>
        {routers ? (
          <div className="flex shrink-0 items-center gap-2">
            <Button
              asChild
              type="button"
              variant="outline"
              size="sm"
              className="w-fit"
              title="Create or update a router from a router spec file"
            >
              <label className={cn("cursor-pointer", importing && "pointer-events-none opacity-60")}>
                {importing ? "Importing…" : "Import YAML"}
                <input
                  type="file"
                  accept=".yaml,.yml,application/yaml,text/yaml"
                  className="sr-only"
                  onChange={(event) => {
                    const file = event.target.files?.[0];
                    event.target.value = "";
                    if (file) void importSpec(file);
                  }}
                />
              </label>
            </Button>
            {/* The empty page has its own Create Router. */}
            {routers.length > 0 ? (
              <Button
                asChild
                type="button"
                variant="outline"
                size="sm"
                className="w-fit shrink-0 border-primary bg-primary text-primary-foreground hover:border-primary hover:bg-primary/90"
              >
                <Link to="/routers/new">
                  <Plus className="mr-1 h-4 w-4" />
                  Create Router
                </Link>
              </Button>
            ) : null}
          </div>
        ) : null}
      </div>
      {importError ? (
        <div className="mb-6 rounded-md border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {importError}
        </div>
      ) : null}

      <div
        className="mb-6 inline-flex h-9 overflow-hidden rounded-md border border-input bg-muted/20 text-[13px]"
        role="group"
        aria-label="Show routers or templates"
      >
        {(
          [
            ["routers", "Your Routers"],
            ["templates", "Router Templates"],
          ] as const
        ).map(([value, label]) => (
          <button
            key={value}
            type="button"
            aria-pressed={tab === value}
            onClick={() => setTab(value)}
            className={cn(
              "h-full border-l border-border px-3 first:border-l-0 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring",
              tab === value
                ? "bg-foreground/15 text-foreground"
                : "text-muted-foreground hover:bg-foreground/5 hover:text-foreground",
            )}
          >
            {label}
          </button>
        ))}
      </div>

      {error ? (
        <div className="mb-6 rounded-md border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {error}
        </div>
      ) : null}
      {tab === "templates" ? null : routers === null && !error ? (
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
                  template={templates?.find(
                    (item) => item.yours && item.source_router_id === router.id,
                  )}
                  onToggleTemplate={templates ? toggleTemplate : undefined}
                />
              ))}
            </div>
          )}
        </>
      ) : null}
      {tab === "templates" && routers && !templates ? (
        templatesError ? (
          <div className="flex items-center gap-3 rounded-md border border-destructive/50 bg-destructive/10 p-3 text-sm">
            {templatesError}
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => setTemplatesLoad((count) => count + 1)}
            >
              Retry
            </Button>
          </div>
        ) : (
          <div className="text-sm text-muted-foreground" aria-live="polite">
            Loading Templates…
          </div>
        )
      ) : null}
      {tab === "templates" && routers && templates ? (
        <ExperimentalRouters
          organizationId={ctx.currentOrg.id}
          templates={templates.filter((item) => !item.yours)}
          routers={routers}
          onChanged={async () => setRouters(await listRouters(ctx.currentOrg.id))}
        />
      ) : null}
      <ConfirmDialog
        open={publishing !== null}
        onOpenChange={(open) => {
          if (!open) setPublishing(null);
        }}
        title="Publish as Template"
        description={
          publishing
            ? `Anyone can launch ${publishing.name} with this template. They pay with their own subscriptions, keys, or credits; yours are never shared.`
            : undefined
        }
        confirmLabel="Publish"
        confirming={publishBusy}
        confirmDisabled={!templateName.trim()}
        onConfirm={() => void publish()}
        error={publishError}
      >
        <label className="mt-4 block text-sm">
          <span className="text-muted-foreground">Template Name</span>
          <Input
            className="mt-1.5"
            value={templateName}
            onChange={(event) => setTemplateName(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && templateName.trim()) void publish();
            }}
            autoFocus
          />
        </label>
        <label className="mt-4 block text-sm">
          <span className="text-muted-foreground">Description (Optional)</span>
          <Input
            className="mt-1.5"
            value={templateDescription}
            onChange={(event) => setTemplateDescription(event.target.value)}
            placeholder="Subagents run on DeepSeek."
            maxLength={1000}
          />
        </label>
        <code className="mt-3 block text-xs text-faint">
          {experimentCommand(templateName.trim() || "<name>")}
        </code>
      </ConfirmDialog>
      <SetupGuide
        open={onboardingOrgId === ctx.currentOrg.id}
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
      className="pointer-events-auto mt-1 flex flex-wrap items-center gap-1.5"
    >
      {agents.map((agent) => (
        <li
          key={agent.value}
          className={cn(
            "inline-flex h-5 items-center gap-0.5 rounded-sm bg-foreground/[0.07] pl-1.5 text-xs text-muted-foreground",
            removable ? "pr-0.5" : "pr-1.5",
          )}
        >
          {agent.label}
          {removable ? (
            <button
              type="button"
              onClick={() => onAssign(defaultRouter.id, agent.value)}
              aria-label={`Move ${agent.label} to the default router`}
              title="Move to the default router"
              className="inline-flex size-4 items-center justify-center rounded-sm hover:bg-foreground/10 hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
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
                className="inline-flex h-5 items-center gap-0.5 rounded-sm border border-dashed border-input px-1.5 text-xs text-faint transition-colors hover:border-foreground/40 hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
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
  template,
  onToggleTemplate,
}: {
  template: ExperimentalRouter | undefined;
  // Absent until templates load.
  onToggleTemplate?: (router: ModelRouter) => Promise<void>;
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
    <Card className="group relative flex min-h-[320px] flex-col overflow-hidden transition-colors hover:border-foreground/25 hover:[&_[data-card-title]]:text-brand">
      <Link
        to={`/routers/${router.id}`}
        aria-label={`Open ${router.name}`}
        className="absolute inset-0 z-10 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
      />
      <div className="pointer-events-none relative z-20 flex flex-1 flex-col">
        <header className="flex min-w-0 items-center gap-3 border-b border-border p-4">
          <span className="grid h-9 w-9 shrink-0 place-items-center rounded-md border border-brand/40 bg-brand/10 text-brand">
            <ActivityIcon className="h-4 w-4" aria-hidden />
          </span>
          <div className="min-w-0">
            <span className="block truncate text-xs text-faint">
              {router.is_default
                ? "Default Router"
                : `${routerStrategyLabel(router.routing_strategy)} Router`}
            </span>
            <h3
              data-card-title
              className="mt-0.5 truncate text-[15px] font-medium tracking-[-0.01em] transition-colors"
            >
              {router.name}
            </h3>
            <RouterAgentPills
              router={router}
              routers={routers}
              onAssign={onAssignCodingAgent}
            />
          </div>
          {/* Copies of others' templates can't be published again. */}
          {!onToggleTemplate ||
          router.client_key?.startsWith("dari-experiment:") ? null : (
            <button
              type="button"
              onClick={() => void onToggleTemplate(router)}
              title={
                template
                  ? `${experimentCommand(template.flag)} · click to unpublish`
                  : "Publish as a template anyone can launch"
              }
              className={cn(
                "pointer-events-auto ml-auto shrink-0 self-start rounded-full border px-2 py-0.5 text-xs transition-colors",
                template
                  ? "border-brand/40 bg-brand/10 text-brand hover:bg-brand/20"
                  : "border-border text-muted-foreground hover:text-foreground",
              )}
            >
              {template ? "Template" : "Publish"}
            </button>
          )}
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
          <div className="mb-2 flex items-center justify-between text-xs text-faint">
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

        <footer className="flex min-h-11 items-center gap-2 border-t border-border px-4 text-xs">
          <span
            className={cn(
              "h-1.5 w-1.5 rounded-full bg-brand",
              activityState === "error" && "bg-destructive",
            )}
            aria-hidden
          />
          <span className="text-muted-foreground">
            {activityHealthLabel(activityState, hasActivity, failedRequests)}
          </span>
          <span className="ml-auto flex items-center gap-1.5 font-medium text-foreground">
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
      <dt className="text-xs text-faint">
        {label}
      </dt>
      <dd className="mt-1.5 truncate text-2xl font-medium tracking-[-0.03em] text-foreground">
        {value}
      </dd>
      <dd className="mt-1 truncate text-xs text-muted-foreground">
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
  if (source === "subscription") return "Subscription";
  return source === "managed" ? "Managed" : "Your Key";
}

function getTime(iso: string): number {
  const time = new Date(iso).getTime();
  return Number.isNaN(time) ? 0 : time;
}

// The template name a router's name suggests, matching the server's default.
function templateSlug(name: string): string {
  return name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 63);
}
