import { useMemo, useState } from "react";
import { Search } from "lucide-react";

import { Checkbox } from "@/components/ui/checkbox";
import { DropdownSelect } from "@/components/ui/dropdown-select";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import type { RouterModel, RouterModelGroup } from "@/lib/auth";
import {
  THINKING_LEVEL_OPTIONS,
  type ReasoningEffort,
} from "@/lib/reasoning";
import {
  effectiveRouterContextWindow,
  formatContextWindow,
  formatCost,
  modelCostLabel,
  modelDisplayName,
  modelThinkingLevelsLabel,
} from "@/routes/routerModels";

type ModelRow = {
  model: RouterModel;
  providerLabel: string;
  unavailable: boolean;
};

export function RouterModelChecklist({
  groups,
  value,
  onChange,
  fastModels,
  onFastModelsChange,
  disabled,
}: {
  groups: RouterModelGroup[];
  value: Record<string, ReasoningEffort[]>;
  onChange: (next: Record<string, ReasoningEffort[]>) => void;
  fastModels: string[];
  onFastModelsChange: (next: string[]) => void;
  disabled?: boolean;
}) {
  const [query, setQuery] = useState("");
  const [providerFilter, setProviderFilter] = useState("all");
  const [thinkingFilter, setThinkingFilter] = useState("all");
  const [visibilityFilter, setVisibilityFilter] = useState("all");
  const selected = useMemo(
    () =>
      new Set(
        Object.entries(value)
          .filter(([, levels]) => levels.length > 0)
          .map(([modelId]) => modelId),
      ),
    [value],
  );
  const fast = useMemo(() => new Set(fastModels), [fastModels]);

  const contextWindow = useMemo(
    () => effectiveRouterContextWindow([...selected], groups),
    [groups, selected],
  );

  const rows = useMemo<ModelRow[]>(() => {
    const catalogIds = new Set(
      groups.flatMap((group) => group.models.map((model) => model.id)),
    );
    const catalogRows = groups.flatMap((group) =>
      group.models.map((model) => ({
        model,
        providerLabel: group.provider_label,
        unavailable: false,
      })),
    );
    const unavailableRows = Object.keys(value)
      .filter((modelId) => !catalogIds.has(modelId))
      .map((modelId) => ({
        model: {
          id: modelId,
          provider: "unavailable",
          display_name: modelId,
          cost: { input: 0, output: 0 },
          supported_thinking_levels: null,
          supports_fast_mode: false,
        },
        providerLabel: "Unavailable",
        unavailable: true,
      }));
    return [...catalogRows, ...unavailableRows];
  }, [groups, value]);

  const providerOptions = useMemo(
    () => [
      { value: "all", label: "All Providers" },
      ...groups.map((group) => ({
        value: group.provider,
        label: group.provider_label,
      })),
      ...(rows.some((row) => row.unavailable)
        ? [{ value: "unavailable", label: "Unavailable" }]
        : []),
    ],
    [groups, rows],
  );

  const filteredRows = useMemo(() => {
    const normalizedQuery = query.trim().toLowerCase();
    return rows.filter(({ model, providerLabel }) => {
      if (providerFilter !== "all" && model.provider !== providerFilter) {
        return false;
      }
      if (visibilityFilter === "selected" && !selected.has(model.id)) {
        return false;
      }
      if (
        thinkingFilter !== "all" &&
        model.supported_thinking_levels != null &&
        !model.supported_thinking_levels.includes(thinkingFilter as ReasoningEffort)
      ) {
        return false;
      }
      if (!normalizedQuery) return true;
      return [
        model.id,
        modelDisplayName(model),
        providerLabel,
        modelCostLabel(model),
        modelThinkingLevelsLabel(model),
      ].some((term) => term.toLowerCase().includes(normalizedQuery));
    });
  }, [providerFilter, query, rows, selected, thinkingFilter, visibilityFilter]);

  const shownIds = filteredRows
    .filter(
      ({ model, unavailable }) =>
        selected.has(model.id) ||
        (!unavailable &&
          (model.supported_thinking_levels == null ||
            Boolean(model.supported_thinking_levels.length))),
    )
    .map(({ model }) => model.id);
  const shownSelectedCount = shownIds.filter((modelId) =>
    selected.has(modelId),
  ).length;
  const allShownSelected =
    shownIds.length > 0 && shownSelectedCount === shownIds.length;

  const toggle = (model: RouterModel) => {
    const next = { ...value };
    if (selected.has(model.id)) {
      delete next[model.id];
      onFastModelsChange(fastModels.filter((modelId) => modelId !== model.id));
    } else if (model.supported_thinking_levels == null) {
      next[model.id] = THINKING_LEVEL_OPTIONS.map((level) => level.value);
    } else if (model.supported_thinking_levels.length) {
      next[model.id] = [...model.supported_thinking_levels];
    }
    onChange(next);
  };

  const toggleFast = (model: RouterModel) => {
    if (!selected.has(model.id) || !model.supports_fast_mode) return;
    onFastModelsChange(
      fast.has(model.id)
        ? fastModels.filter((modelId) => modelId !== model.id)
        : [...fastModels, model.id],
    );
  };

  const toggleLevel = (model: RouterModel, level: ReasoningEffort) => {
    if (
      model.supported_thinking_levels != null &&
      !model.supported_thinking_levels.includes(level)
    ) {
      return;
    }
    const enabled = new Set(value[model.id] ?? []);
    if (enabled.has(level)) enabled.delete(level);
    else enabled.add(level);
    const next = { ...value };
    if (enabled.size === 0) {
      delete next[model.id];
      onFastModelsChange(fastModels.filter((modelId) => modelId !== model.id));
    } else {
      next[model.id] = THINKING_LEVEL_OPTIONS.map((option) => option.value).filter(
        (candidate) => enabled.has(candidate),
      );
    }
    onChange(next);
  };

  const toggleShown = () => {
    const next = { ...value };
    const nextFast = new Set(fastModels);
    for (const { model, unavailable } of filteredRows) {
      if (allShownSelected) {
        delete next[model.id];
        nextFast.delete(model.id);
      } else if (!unavailable && model.supported_thinking_levels == null) {
        next[model.id] = THINKING_LEVEL_OPTIONS.map((level) => level.value);
      } else if (model.supported_thinking_levels?.length) {
        next[model.id] = [...model.supported_thinking_levels];
      }
    }
    onChange(next);
    onFastModelsChange(fastModels.filter((modelId) => nextFast.has(modelId)));
  };

  return (
    <div className="space-y-3">
      <div className="grid gap-2 lg:grid-cols-[minmax(16rem,1fr)_13rem_12rem_11rem]">
        <div className="relative">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Filter Models…"
            aria-label="Filter Models"
            className="pl-9"
            disabled={disabled}
          />
        </div>
        <DropdownSelect
          value={providerFilter}
          onValueChange={setProviderFilter}
          options={providerOptions}
          ariaLabel="Filter By Provider"
          disabled={disabled}
          className="w-full"
        />
        <DropdownSelect
          value={thinkingFilter}
          onValueChange={setThinkingFilter}
          options={[
            { value: "all", label: "All Thinking Levels" },
            ...THINKING_LEVEL_OPTIONS,
          ]}
          ariaLabel="Filter By Thinking Level"
          disabled={disabled}
          className="w-full"
        />
        <DropdownSelect
          value={visibilityFilter}
          onValueChange={setVisibilityFilter}
          options={[
            { value: "all", label: "All Models" },
            { value: "selected", label: "Selected Models" },
          ]}
          ariaLabel="Filter By Selection"
          disabled={disabled}
          className="w-full"
        />
      </div>

      <div className="flex items-center justify-between gap-3 text-xs text-muted-foreground">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
          <span>
            {selected.size} Selected · {filteredRows.length} Shown
          </span>
          <span title="Minimum context window across routable selected models">
            <span className="uppercase tracking-widest">Context Window</span>{" "}
            <span className="text-foreground">
              {contextWindow === null ? "—" : formatContextWindow(contextWindow)}
            </span>
          </span>
        </div>
        <button
          type="button"
          onClick={toggleShown}
          disabled={disabled || shownIds.length === 0}
          className="text-muted-foreground hover:text-foreground disabled:opacity-50"
        >
          {allShownSelected ? "Clear Shown" : "Select Shown"}
        </button>
      </div>

      <div className="overflow-x-auto border border-border">
        <table className="w-full min-w-[94rem] border-collapse text-left text-sm">
          <thead className="border-b border-border text-xs uppercase tracking-widest text-muted-foreground">
            <tr>
              <th className="w-10 px-3 py-2 font-medium">
                <Checkbox
                  checked={allShownSelected}
                  onChange={toggleShown}
                  disabled={disabled || shownIds.length === 0}
                  aria-label={
                    allShownSelected ? "Clear Shown Models" : "Select Shown Models"
                  }
                />
              </th>
              <th className="min-w-64 px-3 py-2 font-medium">Model</th>
              <th className="w-20 px-2 py-2 text-center font-medium">Fast</th>
              <th className="w-32 px-3 py-2 font-medium">Provider</th>
              {THINKING_LEVEL_OPTIONS.map((level) => (
                <th
                  key={level.value}
                  className="w-24 px-2 py-2 text-center font-medium"
                >
                  {level.label}
                </th>
              ))}
              <th className="w-24 px-3 py-2 font-medium">Input /M</th>
              <th className="w-32 px-3 py-2 font-medium">Cached Input /M</th>
              <th className="w-24 px-3 py-2 font-medium">Output /M</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {filteredRows.map(({ model, providerLabel, unavailable }) => {
              const modelSelected = selected.has(model.id);
              const displayName = modelDisplayName(model);
              const fastEnabled = fast.has(model.id);
              const displayedCost =
                fastEnabled && model.fast_mode_cost
                  ? model.fast_mode_cost
                  : model.cost;
              const supported = new Set(
                model.supported_thinking_levels ??
                  (unavailable
                    ? []
                    : THINKING_LEVEL_OPTIONS.map((level) => level.value)),
              );
              return (
                <tr
                  key={model.id}
                  className={cn(
                    "transition-colors hover:bg-muted/20",
                    modelSelected && "bg-muted/20",
                  )}
                >
                  <td className="px-3 py-2">
                    <Checkbox
                      checked={modelSelected}
                      onChange={() => toggle(model)}
                      disabled={
                        disabled ||
                        (!modelSelected &&
                          (unavailable ||
                            model.supported_thinking_levels?.length === 0))
                      }
                      aria-label={`${modelSelected ? "Remove" : "Add"} ${displayName}`}
                    />
                  </td>
                  <td className="px-3 py-2">
                    <button
                      type="button"
                      onClick={() => toggle(model)}
                      disabled={
                        disabled ||
                        (!modelSelected &&
                          (unavailable ||
                            model.supported_thinking_levels?.length === 0))
                      }
                      className="block w-full text-left disabled:cursor-not-allowed"
                      title={model.id}
                    >
                      <span className="block truncate text-foreground">
                        {displayName}
                      </span>
                      <code className="block truncate text-xs text-muted-foreground">
                        {model.id}
                      </code>
                    </button>
                  </td>
                  <td className="px-2 py-2 text-center">
                    {!unavailable && model.supports_fast_mode ? (
                      <Checkbox
                        checked={fastEnabled}
                        onChange={() => toggleFast(model)}
                        disabled={disabled || !modelSelected}
                        aria-label={`${fastEnabled ? "Disable" : "Enable"} Fast Mode for ${displayName}`}
                        title={`${fastEnabled ? "Disable" : "Enable"} Fast Mode for ${displayName}`}
                      />
                    ) : (
                      <span
                        aria-label={`${displayName} does not support Fast Mode`}
                        title={`${displayName} does not support Fast Mode`}
                        className="text-muted-foreground/30"
                      >
                        —
                      </span>
                    )}
                  </td>
                  <td className="px-3 py-2 text-xs text-muted-foreground">
                    {providerLabel}
                  </td>
                  {!unavailable ? (
                    THINKING_LEVEL_OPTIONS.map((level) => {
                      const levelSupported = supported.has(level.value);
                      const levelEnabled = value[model.id]?.includes(level.value) ?? false;
                      const capabilityLabel = `${displayName} ${
                        levelSupported ? "supports" : "does not support"
                      } ${level.label}`;
                      return (
                        <td key={level.value} className="px-2 py-2 text-center">
                          {levelSupported ? (
                            <Checkbox
                              checked={levelEnabled}
                              onChange={() => toggleLevel(model, level.value)}
                              disabled={disabled}
                              aria-label={`${levelEnabled ? "Disable" : "Enable"} ${level.label} for ${displayName}`}
                              title={`${levelEnabled ? "Disable" : "Enable"} ${level.label} for ${displayName}`}
                            />
                          ) : (
                            <span
                              aria-label={capabilityLabel}
                              title={capabilityLabel}
                              className="text-muted-foreground/30"
                            >
                              —
                            </span>
                          )}
                        </td>
                      );
                    })
                  ) : (
                    <td
                      colSpan={THINKING_LEVEL_OPTIONS.length}
                      className="px-3 py-2 text-center text-xs text-muted-foreground"
                    >
                      Not Configured
                    </td>
                  )}
                  {unavailable ? (
                    <td
                      colSpan={3}
                      className="whitespace-nowrap px-3 py-2 text-xs text-muted-foreground"
                    >
                      Unavailable
                    </td>
                  ) : (
                    <>
                      <td className="whitespace-nowrap px-3 py-2 text-xs tabular-nums text-foreground">
                        {formatCost(displayedCost.input)}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2 text-xs tabular-nums text-foreground">
                        {displayedCost.cached_input == null ? (
                          <span className="text-muted-foreground">Input Rate</span>
                        ) : (
                          formatCost(displayedCost.cached_input)
                        )}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2 text-xs tabular-nums text-foreground">
                        {formatCost(displayedCost.output)}
                      </td>
                    </>
                  )}
                </tr>
              );
            })}
          </tbody>
        </table>
        {filteredRows.length === 0 ? (
          <div className="py-8 text-center text-sm text-muted-foreground">
            No Models Match These Filters.
          </div>
        ) : null}
      </div>
    </div>
  );
}
