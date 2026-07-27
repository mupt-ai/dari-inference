import { useEffect, useMemo, useRef, useState } from "react";
import { Link, Navigate, useNavigate, useOutletContext } from "react-router-dom";
import { BookOpen, Copy, Plus } from "lucide-react";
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
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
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
import { cn, errorMessage, formatDate } from "@/lib/utils";
import type { AppContext } from "@/routes/AppLayout";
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
        if (items.length > 0) {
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
                    <RouterCard key={router.id} kind="router" item={router} />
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
    }
  | {
      kind: "template";
      item: RouterTemplate;
      actionsDisabled: boolean;
      creating: boolean;
      onUseTemplate: () => void;
      onCopyAndCustomize: () => void;
    };

function RouterCard(props: RouterCardProps) {
  const { item } = props;
  const isTemplate = props.kind === "template";
  const providers =
    props.kind === "template"
      ? Object.keys(props.item.provider_key_sources)
      : props.item.providers;
  const evalCount =
    props.kind === "template"
      ? props.item.eval_ids.length
      : props.item.evals.length;
  const subtitle =
    props.kind === "template"
      ? props.item.description ?? "A Dari router starting point."
      : `Created ${formatDate(props.item.created_at)}`;

  return (
    <Card className="group relative flex h-full flex-col transition-colors hover:border-brand-dark hover:[&_[data-card-title]]:text-brand-dark">
      {!isTemplate ? (
        <Link
          to={`/routers/${item.id}`}
          aria-label={`Open ${item.name}`}
          className="absolute inset-0 z-0 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        />
      ) : null}
      <CardHeader
        className={cn(
          "relative z-10 flex min-w-0 flex-col gap-1.5 space-y-0",
          !isTemplate && "pointer-events-none",
        )}
      >
        <div className="flex min-w-0 items-center gap-2">
          <CardTitle data-card-title className="truncate">
            {item.name}
          </CardTitle>
          {props.kind === "router" && props.item.is_default ? (
            <span className="shrink-0 border border-brand/40 bg-brand/10 px-1.5 py-0.5 text-[10px] leading-none text-brand">
              Default
            </span>
          ) : null}
        </div>
        <CardDescription className={cn(isTemplate && "line-clamp-2")}>
          {subtitle}
        </CardDescription>
      </CardHeader>
      <CardContent
        className={cn(
          "relative z-10 flex flex-1 flex-col",
          !isTemplate && "pointer-events-none",
        )}
      >
        <div className="flex flex-col gap-1 text-xs leading-4 text-muted-foreground">
          <div className="flex min-w-0 items-center gap-1.5">
            <span className="shrink-0 uppercase tracking-widest">ID</span>
            <code className="min-w-0 truncate text-foreground">{item.id}</code>
          </div>
          <div className="flex items-center gap-1.5">
            <span className="uppercase tracking-widest">Models</span>
            <span className="text-foreground">{item.enabled_models.length}</span>
          </div>
          <div className="flex items-center gap-1.5">
            <span className="uppercase tracking-widest">Evals</span>
            <span className="text-foreground">{evalCount}</span>
          </div>
          <div className="flex items-center gap-1.5">
            <span className="uppercase tracking-widest">Strategy</span>
            <span className="text-foreground">
              {routerStrategyLabel(item.routing_strategy)}
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="uppercase tracking-widest">Providers</span>
            {providers.length > 0 ? (
              providers.map((provider) => (
                <span
                  key={provider}
                  className="inline-flex h-[18px] items-center rounded border border-border bg-muted/40 px-2 text-[11px] leading-none text-foreground"
                >
                  {providerLabel(provider)} ·{" "}
                  {providerKeySourceLabel(item.provider_key_sources[provider])}
                </span>
              ))
            ) : (
              <span className="text-foreground">None</span>
            )}
          </div>
        </div>
        {props.kind === "template" ? (
          <div className="mt-auto flex flex-wrap gap-2 pt-4">
            <Button
              type="button"
              size="sm"
              disabled={props.actionsDisabled}
              onClick={props.onUseTemplate}
            >
              <Plus className="mr-1 h-4 w-4" />
              {props.creating ? "Creating…" : "Use Template"}
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={props.actionsDisabled}
              onClick={props.onCopyAndCustomize}
            >
              <Copy className="mr-1 h-4 w-4" />
              Copy &amp; Customize
            </Button>
          </div>
        ) : null}
      </CardContent>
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
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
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
