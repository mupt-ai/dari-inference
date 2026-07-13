import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useOutletContext } from "react-router-dom";
import { Plus } from "lucide-react";

import {
  ListSearchSortControls,
  NoSearchResults,
} from "@/components/ListSearchSortControls";
import { TabButton } from "@/components/TabButton";
import { Button } from "@/components/ui/button";
import { useRouterModelCatalog } from "@/hooks/useRouterModelCatalog";
import type { RouterModel } from "@/lib/auth";
import type { AppContext } from "@/routes/AppLayout";
import {
  formatCost,
  modelDisplayName,
  modelThinkingLevelsLabel,
} from "@/routes/routerModels";

const SORT_OPTIONS = [
  { value: "provider-asc", label: "Provider A–Z" },
  { value: "model-asc", label: "Model ID A–Z" },
  { value: "name-asc", label: "Name A–Z" },
  { value: "price-asc", label: "Input Price Low To High" },
] as const;

type SortOption = (typeof SORT_OPTIONS)[number]["value"];
type ModelTab = "your" | "public";

type ModelRow = RouterModel & {
  provider_label: string;
};

type ModelProviderGroup = {
  provider: string;
  provider_label: string;
  models: ModelRow[];
};

export default function Models() {
  const ctx = useOutletContext<AppContext>();
  const { groups, error } = useRouterModelCatalog(ctx.currentOrg.id);
  const [activeTab, setActiveTab] = useState<ModelTab>("your");
  const [searchQuery, setSearchQuery] = useState("");
  const [sortBy, setSortBy] = useState<SortOption>("provider-asc");

  const models = useMemo<ModelRow[]>(() => {
    if (!groups) return [];
    return groups.flatMap((group) =>
      group.models.map((model) => ({
        ...model,
        provider_label: model.provider_label ?? group.provider_label,
      }))
    );
  }, [groups]);

  const yourModels = useMemo(
    () => models.filter((model) => model.custom),
    [models]
  );
  const publicModels = useMemo(
    () => models.filter((model) => !model.custom),
    [models]
  );

  useEffect(() => {
    if (groups === null) return;
    if (yourModels.length === 0 && publicModels.length > 0) {
      setActiveTab("public");
    }
  }, [groups, publicModels.length, yourModels.length]);

  // Reset the view when switching orgs so a prior tab/search doesn't carry
  // over to a different org's catalog.
  useEffect(() => {
    setActiveTab("your");
    setSearchQuery("");
  }, [ctx.currentOrg.id]);

  // Search is scoped to the active tab; clear it when switching tabs.
  useEffect(() => {
    setSearchQuery("");
  }, [activeTab]);

  const activeModels = activeTab === "your" ? yourModels : publicModels;
  const visibleGroups = useMemo(
    () => buildVisibleModelGroups(activeModels, searchQuery, sortBy),
    [activeModels, searchQuery, sortBy]
  );
  const visibleModelCount = visibleGroups.reduce(
    (count, group) => count + group.models.length,
    0
  );

  return (
    <div className="px-6 py-6">
      <div className="mb-6 flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <h1 className="text-xl font-medium">Models</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Browse public router models and register BYOK endpoints for your org.
          </p>
        </div>
        {groups !== null && !error ? (
          <Button
            asChild
            type="button"
            variant="outline"
            size="sm"
            className="w-fit shrink-0 bg-white text-black hover:bg-white/90"
          >
            <Link to="/models/new">
              <Plus className="mr-1 h-4 w-4" />
              Add Model
            </Link>
          </Button>
        ) : null}
      </div>

      {error ? (
        <div className="mb-6 border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {error}
        </div>
      ) : null}

      {groups === null && !error ? (
        <div className="text-sm text-muted-foreground" aria-live="polite">
          Loading Models…
        </div>
      ) : models.length === 0 && !error ? (
        <YourModelsEmptyState />
      ) : models.length > 0 ? (
        <div className="space-y-4">
          <div className="flex gap-6 border-b border-border">
            <TabButton
              active={activeTab === "your"}
              onClick={() => setActiveTab("your")}
            >
              Your Models
            </TabButton>
            <TabButton
              active={activeTab === "public"}
              onClick={() => setActiveTab("public")}
            >
              Public Models
            </TabButton>
          </div>

          <ListSearchSortControls
            searchValue={searchQuery}
            onSearchChange={setSearchQuery}
            searchPlaceholder="Search Models…"
            searchAriaLabel="Search Models"
            sortValue={sortBy}
            onSortChange={setSortBy}
            sortOptions={SORT_OPTIONS}
            sortAriaLabel="Sort Models"
          />

          {activeModels.length === 0 ? (
            activeTab === "your" ? (
              <YourModelsEmptyState />
            ) : (
              <PublicModelsEmptyState />
            )
          ) : visibleModelCount === 0 ? (
            <NoSearchResults
              title="No Models Found"
              description="Try another search term or clear the search to see all models."
              onClear={() => setSearchQuery("")}
            />
          ) : (
            <ModelProviderGroups
              groups={visibleGroups}
              editable={activeTab === "your"}
            />
          )}
        </div>
      ) : null}
    </div>
  );
}

function YourModelsEmptyState() {
  return (
    <div className="flex flex-col gap-4 border border-border bg-muted/20 p-4">
      <div className="space-y-1">
        <h3 className="text-sm font-medium">No Models Yet</h3>
        <p className="text-sm text-muted-foreground">
          Add an endpoint and credential, then use it in routers.
        </p>
      </div>
      <Button asChild type="button" size="sm" className="w-fit shrink-0">
        <Link to="/models/new">
          <Plus className="mr-1 h-4 w-4" />
          Add Model
        </Link>
      </Button>
    </div>
  );
}

function PublicModelsEmptyState() {
  return (
    <div className="border border-border bg-muted/20 p-4 text-sm text-muted-foreground">
      No Public Models are available yet.
    </div>
  );
}

function ModelProviderGroups({
  groups,
  editable,
}: {
  groups: ModelProviderGroup[];
  editable: boolean;
}) {
  return (
    <div className="space-y-6">
      {groups.map((group) => (
        <section key={group.provider} className="space-y-3">
          <div className="border-b border-border pb-2">
            <h2 className="text-sm font-medium">{group.provider_label}</h2>
          </div>
          <ModelTable models={group.models} editable={editable} />
        </section>
      ))}
    </div>
  );
}

function ModelTable({
  models,
  editable,
}: {
  models: ModelRow[];
  editable: boolean;
}) {
  const navigate = useNavigate();
  return (
    <div className="overflow-x-auto border border-border">
      <table className="w-full min-w-[44rem] table-fixed border-collapse text-sm">
        <thead>
          <tr className="border-b border-border text-left text-xs uppercase tracking-widest text-muted-foreground">
            <th className="px-3 py-2 font-normal">Model</th>
            <th className="w-32 px-3 py-2 font-normal">Input /M</th>
            <th className="w-40 px-3 py-2 font-normal">Cached Input /M</th>
            <th className="w-32 px-3 py-2 font-normal">Output /M</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {models.map((model) => {
            const modelHref = editable
              ? `/models/edit?model=${encodeURIComponent(model.id)}`
              : `/models/view?model=${encodeURIComponent(model.id)}`;
            return (
              <tr
                key={`${model.provider}:${model.id}`}
                onClick={() => navigate(modelHref)}
                className="cursor-pointer transition-colors hover:bg-muted/20 focus-within:bg-muted/20"
              >
                <td className="px-3 py-2">
                  <Link
                    to={modelHref}
                    onClick={(event) => event.stopPropagation()}
                    className="block focus:outline-none focus-visible:text-brand"
                  >
                    <ModelIdentity model={model} />
                  </Link>
                </td>
                <td className="whitespace-nowrap px-3 py-2 tabular-nums text-foreground">
                  {formatCost(model.cost.input)}
                </td>
                <td className="whitespace-nowrap px-3 py-2 tabular-nums text-foreground">
                  {model.cost.cached_input == null ? (
                    <span className="text-xs text-muted-foreground">Input Rate</span>
                  ) : (
                    formatCost(model.cost.cached_input)
                  )}
                </td>
                <td className="whitespace-nowrap px-3 py-2 tabular-nums text-foreground">
                  {formatCost(model.cost.output)}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function ModelIdentity({ model }: { model: ModelRow }) {
  return (
    <>
      <div className="truncate font-medium text-foreground">
        {modelDisplayName(model)}
      </div>
      <div className="truncate font-mono text-xs text-muted-foreground">
        {model.id}
      </div>
    </>
  );
}

function buildVisibleModelGroups(
  models: ModelRow[],
  searchQuery: string,
  sortBy: SortOption
): ModelProviderGroup[] {
  const query = searchQuery.trim().toLowerCase();
  const visibleModels = query
    ? models.filter((model) => modelMatchesQuery(model, query))
    : models;
  const grouped = new Map<string, ModelProviderGroup>();
  for (const model of visibleModels) {
    const group = grouped.get(model.provider);
    if (group) {
      group.models.push(model);
    } else {
      grouped.set(model.provider, {
        provider: model.provider,
        provider_label: model.provider_label,
        models: [model],
      });
    }
  }
  return [...grouped.values()]
    .sort(compareProviderGroups)
    .map((group) => ({
      ...group,
      models: [...group.models].sort((left, right) =>
        compareModels(left, right, sortBy)
      ),
    }));
}

function modelMatchesQuery(model: ModelRow, query: string): boolean {
  return [
    model.id,
    model.provider,
    model.provider_label,
    model.display_name,
    model.native_model_id,
    model.base_url,
    modelThinkingLevelsLabel(model),
    model.custom ? "Your Model" : "Public Model",
    model.custom ? "Your Models" : "Public Models",
  ].some((value) => value?.toLowerCase().includes(query));
}

function compareModels(
  left: ModelRow,
  right: ModelRow,
  sortBy: SortOption
): number {
  switch (sortBy) {
    case "provider-asc":
      return compareByProviderThenModel(left, right);
    case "model-asc":
      return (
        compareStrings(left.id, right.id) ||
        compareStrings(left.provider, right.provider)
      );
    case "name-asc":
      return (
        compareStrings(modelDisplayName(left), modelDisplayName(right)) ||
        compareByProviderThenModel(left, right)
      );
    case "price-asc":
      return left.cost.input - right.cost.input || compareByProviderThenModel(left, right);
  }
}

function compareByProviderThenModel(left: ModelRow, right: ModelRow): number {
  return (
    compareStrings(left.provider_label, right.provider_label) ||
    compareStrings(left.provider, right.provider) ||
    compareStrings(left.id, right.id)
  );
}

function compareProviderGroups(left: ModelProviderGroup, right: ModelProviderGroup) {
  return (
    compareStrings(left.provider_label, right.provider_label) ||
    compareStrings(left.provider, right.provider)
  );
}

function compareStrings(left: string, right: string): number {
  return left.localeCompare(right, undefined, { sensitivity: "base" });
}
