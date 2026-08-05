import { FilterX } from "lucide-react";

import { Button } from "@/components/ui/button";
import { DropdownSelect } from "@/components/ui/dropdown-select";
import type { RoutingActivityFilterOptions } from "@/lib/routingActivity";
import { cn } from "@/lib/utils";
import { DateRangeFilter } from "@/routes/observability/DateRangeFilter";
import {
  SearchableMultiSelect,
  type MultiSelectOption,
} from "@/routes/observability/SearchableMultiSelect";
import { formatProviderName } from "@/routes/observability/activityMetrics";
import { SourceProtocolFilter } from "@/routes/observability/SourceProtocolFilter";
import {
  DEFAULT_FILTERS,
  replaceIdentityKindSelection,
} from "@/routes/observability/activityFilterParams";
import type { DashboardFilters } from "@/routes/observability/types";

const statusOptions = [
  { value: "all", label: "All Statuses" },
  { value: "completed", label: "Completed" },
  { value: "provider_error", label: "Provider Error" },
  { value: "selector_error", label: "Selector Error" },
  { value: "aborted", label: "Aborted" },
];

export type ObservabilityFilterOptions = {
  routers: Array<{ value: string; label: string }>;
  people: MultiSelectOption[];
  apiKeys: MultiSelectOption[];
  models: MultiSelectOption[];
  providers: Array<{ value: string; label: string }>;
};

export function activityFilterOptions(
  options: RoutingActivityFilterOptions | null | undefined,
  selected: DashboardFilters,
): ObservabilityFilterOptions {
  const routers = (options?.routers ?? []).map((router) => ({
    value: router.id,
    label: router.name,
  }));
  if (
    selected.routerId !== "all" &&
    !routers.some((option) => option.value === selected.routerId)
  ) {
    routers.push({ value: selected.routerId, label: selected.routerId });
  }

  const people = (options?.users ?? []).map((user) => ({
    value: user.id,
    label: user.name,
    detail: user.email,
  }));
  const apiKeys = (options?.api_keys ?? []).map((apiKey) => ({
    value: apiKey.id,
    label: apiKey.label,
    detail: `${apiKey.assigned_user_name ?? "Shared / Unassigned"} · ${apiKey.key_prefix}…`,
  }));
  for (const identity of selected.peopleOrKeys) {
    const [kind, id] = identity.split(":", 2);
    if (kind === "person") {
      if (!id || people.some((option) => option.value === id)) continue;
      people.push({
        value: id,
        label: "Selected Person",
        detail: id,
      });
      continue;
    }
    if (kind === "key") {
      if (!id || apiKeys.some((option) => option.value === id)) continue;
      apiKeys.push({
        value: id,
        label: "Selected API Key",
        detail: id,
      });
    }
  }

  const models = (options?.models ?? []).map((model) => ({
    value: model.id,
    label: model.id,
    detail: model.providers.join(", "),
  }));
  for (const model of selected.models) {
    if (models.some((option) => option.value === model)) continue;
    models.push({ value: model, label: model, detail: "" });
  }

  const providers = (options?.providers ?? []).map((provider) => ({
    value: provider,
    label: formatProviderName(provider),
  }));
  if (
    selected.provider !== "all" &&
    !providers.some((option) => option.value === selected.provider)
  ) {
    providers.push({
      value: selected.provider,
      label: formatProviderName(selected.provider),
    });
  }

  return {
    routers,
    people,
    apiKeys,
    models,
    providers,
  };
}

export function Filters({
  value,
  onChange,
  options,
  placement = "bar",
  showSourceProtocols = false,
}: {
  value: DashboardFilters;
  onChange: (value: DashboardFilters) => void;
  options: ObservabilityFilterOptions;
  placement?: "bar" | "tab-line";
  showSourceProtocols?: boolean;
}) {
  const update = <K extends keyof DashboardFilters>(
    key: K,
    next: DashboardFilters[K],
  ) => onChange({ ...value, [key]: next });
  const canReset = !activityFiltersAreDefault(value, showSourceProtocols);
  const selectedPeople = value.peopleOrKeys.filter((identity) =>
    identity.startsWith("person:"),
  );
  const selectedApiKeys = value.peopleOrKeys.filter((identity) =>
    identity.startsWith("key:"),
  );
  const peopleFilterOptions = options.people.map((person) => ({
    ...person,
    value: `person:${person.value}`,
  }));
  const apiKeyFilterOptions = options.apiKeys.map((apiKey) => ({
    ...apiKey,
    value: `key:${apiKey.value}`,
  }));

  return (
    <div
      className={cn(
        "flex gap-2",
        placement === "bar"
          ? "flex-col border-y border-border bg-card/40 px-4 py-3 lg:flex-row lg:items-center lg:justify-between"
          : "w-full min-w-max items-center py-2",
      )}
    >
      <div
        className={cn(
          "flex min-w-0 gap-2",
          placement === "bar" ? "flex-wrap" : "flex-nowrap",
        )}
      >
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={!canReset}
          onClick={() =>
            onChange({
              ...DEFAULT_FILTERS,
              sourceProtocols: showSourceProtocols
                ? DEFAULT_FILTERS.sourceProtocols
                : value.sourceProtocols,
              peopleOrKeys: [],
              models: [],
            })
          }
          aria-label="Reset Activity Filters"
          title="Reset Activity Filters"
          className="size-8 shrink-0 p-0 text-muted-foreground hover:text-foreground"
        >
          <FilterX className="size-3.5" aria-hidden="true" />
        </Button>
        {showSourceProtocols ? (
          <SourceProtocolFilter
            value={value.sourceProtocols}
            onChange={(next) => update("sourceProtocols", next)}
          />
        ) : null}
        <div className="shrink-0">
          <DropdownSelect
            value={value.routerId}
            onValueChange={(next) => update("routerId", next)}
            options={[
              { value: "all", label: "All Routers" },
              ...options.routers,
            ]}
            ariaLabel="Filter by router"
            className={cn(
              "h-8 px-2 text-xs",
              placement === "bar" ? "w-48" : "w-40",
            )}
            selectedOptionStyle="accent"
          />
        </div>
        <SearchableMultiSelect
          value={selectedPeople}
          onChange={(next) =>
            update(
              "peopleOrKeys",
              replaceIdentityKindSelection(value.peopleOrKeys, "person", next),
            )
          }
          options={peopleFilterOptions}
          title="Select People"
          description="Include traffic attributed to any selected person."
          allLabel="All People"
          countLabel="People"
          ariaLabel="Filter by people"
          className="w-36"
          allWhenEmpty
        />
        <SearchableMultiSelect
          value={selectedApiKeys}
          onChange={(next) =>
            update(
              "peopleOrKeys",
              replaceIdentityKindSelection(value.peopleOrKeys, "key", next),
            )
          }
          options={apiKeyFilterOptions}
          title="Select API Keys"
          description="Include traffic attributed to any selected API key."
          allLabel="All API Keys"
          countLabel="API Keys"
          ariaLabel="Filter by API keys"
          className="w-36"
          allWhenEmpty
        />
        <SearchableMultiSelect
          value={value.models}
          onChange={(next) => update("models", next)}
          options={options.models}
          title="Select Models"
          description="Include requests routed to any selected downstream model."
          allLabel="All Models"
          countLabel="Models"
          ariaLabel="Filter by model"
          className={placement === "bar" ? "w-44" : "w-40"}
          allWhenEmpty
        />
        <DropdownSelect
          value={value.provider}
          onValueChange={(next) => update("provider", next)}
          options={[
            { value: "all", label: "All Providers" },
            ...options.providers,
          ]}
          ariaLabel="Filter by provider"
          className={cn(
            "h-8 px-2 text-xs",
            placement === "bar" ? "w-40" : "w-44",
          )}
          selectedOptionStyle="accent"
        />
        <DropdownSelect
          value={value.status}
          onValueChange={(next) => update("status", next)}
          options={statusOptions}
          ariaLabel="Filter by request status"
          className={cn(
            "h-8 px-2 text-xs",
            "w-40",
          )}
          selectedOptionStyle="accent"
        />
        <DateRangeFilter
          value={{
            range: value.range,
            rangeStart: value.rangeStart,
            rangeEnd: value.rangeEnd,
          }}
          onChange={(next) => onChange({ ...value, ...next })}
        />
      </div>
    </div>
  );
}

function activityFiltersAreDefault(
  filters: DashboardFilters,
  includeSourceProtocols: boolean,
): boolean {
  const sourceProtocolsAreDefault =
    !includeSourceProtocols ||
    (filters.sourceProtocols.length === DEFAULT_FILTERS.sourceProtocols.length &&
      filters.sourceProtocols.every(
        (protocol, index) =>
          protocol === DEFAULT_FILTERS.sourceProtocols[index],
      ));
  return (
    filters.range === DEFAULT_FILTERS.range &&
    filters.rangeStart === null &&
    filters.rangeEnd === null &&
    filters.routerId === DEFAULT_FILTERS.routerId &&
    filters.peopleOrKeys.length === 0 &&
    filters.models.length === 0 &&
    filters.provider === DEFAULT_FILTERS.provider &&
    filters.status === DEFAULT_FILTERS.status &&
    sourceProtocolsAreDefault
  );
}
