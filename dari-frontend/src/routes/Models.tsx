import { useEffect, useMemo, useState } from "react";
import { Link, useOutletContext } from "react-router-dom";
import { Plus, Search } from "lucide-react";

import { Input } from "@/components/ui/input";
import { RouterModelChecklist } from "@/components/RouterModelChecklist";
import { TabButton } from "@/components/TabButton";
import { Button } from "@/components/ui/button";
import { useRouterModelCatalog } from "@/hooks/useRouterModelCatalog";
import type { RouterModelGroup } from "@/lib/auth";
import type { AppContext } from "@/routes/AppLayout";

type ModelTab = "your" | "public";

export default function Models() {
  const ctx = useOutletContext<AppContext>();
  const { groups, error } = useRouterModelCatalog(ctx.currentOrg.id);
  const [activeTab, setActiveTab] = useState<ModelTab>("your");
  const [searchQuery, setSearchQuery] = useState("");

  const models = useMemo(() => {
    if (!groups) return [];
    return groups.flatMap((group) => group.models);
  }, [groups]);

  const yourModels = useMemo(
    () => models.filter((model) => model.custom),
    [models],
  );
  const publicModels = useMemo(
    () => models.filter((model) => !model.custom),
    [models],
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
    () => buildVisibleModelGroups(activeModels, groups ?? [], searchQuery),
    [activeModels, groups, searchQuery],
  );
  const visibleModelCount = visibleGroups.reduce(
    (count, group) => count + group.models.length,
    0,
  );
  const editable = activeTab === "your";

  const modelHref = (modelId: string) =>
    editable
      ? `/models/edit?model=${encodeURIComponent(modelId)}`
      : `/models/view?model=${encodeURIComponent(modelId)}`;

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

          <div className="relative">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
            <Input
              type="search"
              value={searchQuery}
              onChange={(event) => setSearchQuery(event.target.value)}
              placeholder="Search Models…"
              aria-label="Search Models"
              className="pl-9"
            />
          </div>

          {activeModels.length === 0 ? (
            activeTab === "your" ? (
              <YourModelsEmptyState />
            ) : (
              <PublicModelsEmptyState />
            )
          ) : visibleModelCount === 0 ? (
            <div className="border border-border bg-muted/20 p-4 text-sm text-muted-foreground">
              No Models Found. Try another search term or clear the search to
              see all models.
            </div>
          ) : (
            <RouterModelChecklist
              groups={visibleGroups}
              readonly
              modelHref={modelHref}
              autoExpandDeprecated={searchQuery.trim().length > 0}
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

// Filter the active tab's models by the search query and re-group by provider,
// preserving the catalog's group ordering and provider labels.
function buildVisibleModelGroups(
  modelIds: { id: string }[],
  groups: RouterModelGroup[],
  searchQuery: string,
): RouterModelGroup[] {
  const query = searchQuery.trim().toLowerCase();
  const idSet = new Set(modelIds.map((m) => m.id));
  // Match the checklist's display label override so searching "Open Source"
  // finds Fireworks-hosted models.
  const SECTION_LABEL_OVERRIDES: Record<string, string> = {
    fireworks: "Open Source",
  };
  return groups
    .map((group) => ({
      ...group,
      models: group.models.filter(
        (model) =>
          idSet.has(model.id) &&
          (query
            ? [
                model.id,
                model.display_name,
                group.provider_label,
                model.provider,
                SECTION_LABEL_OVERRIDES[model.provider] ?? group.provider_label,
              ].some((value) => value?.toLowerCase().includes(query))
            : true),
      ),
    }))
    .filter((group) => group.models.length > 0);
}
