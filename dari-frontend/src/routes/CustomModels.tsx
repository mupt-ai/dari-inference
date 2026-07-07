import { useMemo, useState } from "react";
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
import { useRouterModelCatalog } from "@/hooks/useRouterModelCatalog";
import type { RouterModel } from "@/lib/auth";
import type { AppContext } from "@/routes/AppLayout";
import { modelDisplayName, providerLabel } from "@/routes/routerModels";

const SORT_OPTIONS = [
  { value: "provider-asc", label: "Provider A–Z" },
  { value: "model-asc", label: "Model ID A–Z" },
  { value: "name-asc", label: "Name A–Z" },
  { value: "price-asc", label: "Input Price Low To High" },
] as const;
type SortOption = (typeof SORT_OPTIONS)[number]["value"];

type CustomModelRow = RouterModel & {
  provider_label: string;
};

export default function CustomModels() {
  const ctx = useOutletContext<AppContext>();
  const { groups, error } = useRouterModelCatalog(ctx.currentOrg.id);
  const [searchQuery, setSearchQuery] = useState("");
  const [sortBy, setSortBy] = useState<SortOption>("provider-asc");

  const customModels = useMemo<CustomModelRow[]>(() => {
    if (!groups) return [];
    return groups
      .flatMap((group) =>
        group.models
          .filter((model) => model.custom)
          .map((model) => ({
            ...model,
            provider_label: model.provider_label ?? group.provider_label,
          })),
      )
      .sort(compareByProviderThenModel);
  }, [groups]);

  const visibleModels = useMemo(() => {
    const query = searchQuery.trim().toLowerCase();
    const filtered = query
      ? customModels.filter((model) => customModelMatchesQuery(model, query))
      : customModels;
    return [...filtered].sort((a, b) => compareCustomModels(a, b, sortBy));
  }, [customModels, searchQuery, sortBy]);

  return (
    <div className="px-6 py-6">
      <div className="mb-6 flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <h1 className="text-xl font-medium">Custom Models</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Register BYOK endpoints. Calls use your key and do not spend Dari credits.
          </p>
        </div>
        {customModels.length > 0 ? (
          <Button
            asChild
            type="button"
            variant="outline"
            size="sm"
            className="w-fit shrink-0 bg-white text-black hover:bg-white/90"
          >
            <Link to="/custom-models/new">
              <Plus className="mr-1 h-4 w-4" />
              Add Custom Model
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
          Loading Custom Models…
        </div>
      ) : customModels.length === 0 && !error ? (
        <EmptyState />
      ) : customModels.length > 0 ? (
        <>
          <ListSearchSortControls
            searchValue={searchQuery}
            onSearchChange={setSearchQuery}
            searchPlaceholder="Search Custom Models…"
            searchAriaLabel="Search Custom Models"
            sortValue={sortBy}
            onSortChange={setSortBy}
            sortOptions={SORT_OPTIONS}
            sortAriaLabel="Sort Custom Models"
          />

          {visibleModels.length === 0 ? (
            <NoSearchResults
              title="No Custom Models Found"
              description="Try another search term or clear the search to see all custom models."
              onClear={() => setSearchQuery("")}
            />
          ) : (
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              {visibleModels.map((model) => (
                <CustomModelCard key={`${model.provider}:${model.id}`} model={model} />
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
          <h3 className="text-sm font-medium">No Custom Models Yet</h3>
          <p className="text-sm text-muted-foreground">
            Add an endpoint and credential, then use it in routers.
          </p>
        </div>
        <Button asChild type="button" size="sm" className="w-fit shrink-0">
          <Link to="/custom-models/new">
            <Plus className="mr-1 h-4 w-4" />
            Add Custom Model
          </Link>
        </Button>
      </div>
    </div>
  );
}

function CustomModelCard({ model }: { model: CustomModelRow }) {
  return (
    <Link
      to={`/custom-models/edit?model=${encodeURIComponent(model.id)}`}
      className="block focus:outline-none focus:ring-1 focus:ring-brand"
    >
      <Card className="h-full transition-colors hover:border-foreground/40">
        <CardHeader className="flex min-w-0 flex-col gap-1.5 space-y-0">
          <CardTitle className="truncate">{modelDisplayName(model)}</CardTitle>
          <CardDescription className="truncate font-mono">
            {model.id}
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-1 text-xs leading-4 text-muted-foreground">
          <Meta label="ID" value={model.id} mono />
          <Meta label="Provider" value={`${model.provider_label} · BYOK`} />
          <Meta label="Credential" value={model.credential_id ?? "—"} mono />
          <Meta label="Native ID" value={model.native_model_id ?? "—"} mono />
          <Meta
            label="Pricing"
            value={`In ${formatCost(model.cost.input)}/M · Out ${formatCost(model.cost.output)}/M`}
          />
        </CardContent>
      </Card>
    </Link>
  );
}

function Meta({
  label,
  value,
  mono = false,
}: {
  label: string;
  value: string;
  mono?: boolean;
}) {
  return (
    <div className="flex min-w-0 items-center gap-1.5">
      <span className="shrink-0 uppercase tracking-widest">{label}</span>
      <span
        className={
          mono
            ? "min-w-0 truncate font-mono text-foreground"
            : "min-w-0 truncate text-foreground"
        }
      >
        {value}
      </span>
    </div>
  );
}

function customModelMatchesQuery(model: CustomModelRow, query: string): boolean {
  return [
    model.id,
    model.provider,
    model.provider_label,
    model.display_name,
    model.native_model_id,
    model.base_url,
  ].some((value) => value?.toLowerCase().includes(query));
}

function compareCustomModels(
  left: CustomModelRow,
  right: CustomModelRow,
  sortBy: SortOption,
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
      return (
        left.cost.input - right.cost.input || compareByProviderThenModel(left, right)
      );
  }
}

function compareByProviderThenModel(
  left: CustomModelRow,
  right: CustomModelRow
): number {
  return (
    compareStrings(providerLabel(left.provider), providerLabel(right.provider)) ||
    compareStrings(left.provider, right.provider) ||
    compareStrings(left.id, right.id)
  );
}

function compareStrings(left: string, right: string): number {
  return left.localeCompare(right, undefined, { sensitivity: "base" });
}

function formatCost(value: number): string {
  return `$${value.toLocaleString(undefined, {
    maximumFractionDigits: value < 1 ? 3 : 2,
  })}`;
}
