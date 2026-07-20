import { DropdownSelect } from "@/components/ui/dropdown-select";
import { DateRangeFilter } from "@/routes/observability/DateRangeFilter";
import {
  SearchableMultiSelect,
  type MultiSelectOption,
} from "@/routes/observability/SearchableMultiSelect";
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
  identities: MultiSelectOption[];
  models: MultiSelectOption[];
  providers: Array<{ value: string; label: string }>;
};

export const DEFAULT_FILTERS: DashboardFilters = {
  range: "1w",
  rangeStart: null,
  rangeEnd: null,
  routerId: "all",
  peopleOrKeys: [],
  models: [],
  provider: "all",
  status: "all",
};

export function Filters({
  value,
  onChange,
  options,
}: {
  value: DashboardFilters;
  onChange: (value: DashboardFilters) => void;
  options: ObservabilityFilterOptions;
}) {
  const update = <K extends keyof DashboardFilters>(
    key: K,
    next: DashboardFilters[K]
  ) => onChange({ ...value, [key]: next });

  return (
    <div className="flex flex-col gap-3 border-y border-border bg-card/40 px-4 py-3 lg:flex-row lg:items-center lg:justify-between">
      <div className="flex min-w-0 flex-wrap gap-2">
        <DropdownSelect
          value={value.routerId}
          onValueChange={(next) => update("routerId", next)}
          options={[
            { value: "all", label: "All Routers" },
            ...options.routers,
          ]}
          ariaLabel="Filter by router"
          className="h-8 w-48 px-2 text-xs"
          selectedOptionStyle="accent"
        />
        <SearchableMultiSelect
          value={value.peopleOrKeys}
          onChange={(next) => update("peopleOrKeys", next)}
          options={options.identities}
          title="Select People & Keys"
          description="Include traffic attributed to any selected person or API key."
          allLabel="All People & Keys"
          countLabel="People & Keys"
          ariaLabel="Filter by people and keys"
          className="w-52"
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
          className="w-44"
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
          className="h-8 w-40 px-2 text-xs"
          selectedOptionStyle="accent"
        />
        <DropdownSelect
          value={value.status}
          onValueChange={(next) => update("status", next)}
          options={statusOptions}
          ariaLabel="Filter by request status"
          className="h-8 w-40 px-2 text-xs"
          selectedOptionStyle="accent"
        />
      </div>

      <div className="shrink-0">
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
