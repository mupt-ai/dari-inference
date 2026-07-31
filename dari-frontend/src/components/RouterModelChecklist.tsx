import { useMemo, useState } from "react";
import { Check, ChevronDown, ChevronRight, Minus, Search } from "lucide-react";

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

type ModelSection = {
  key: string;
  label: string;
  provider: string;
  rows: ModelRow[];
  deprecated: boolean;
};

export function RouterModelChecklist({
  groups,
  value,
  onChange,
  fastModels,
  onFastModelsChange,
  disabled,
  readonly,
  modelHref,
  autoExpandDeprecated,
}: {
  groups: RouterModelGroup[];
  value?: Record<string, ReasoningEffort[]>;
  onChange?: (next: Record<string, ReasoningEffort[]>) => void;
  fastModels?: string[];
  onFastModelsChange?: (next: string[]) => void;
  disabled?: boolean;
  readonly?: boolean;
  modelHref?: (modelId: string) => string;
  autoExpandDeprecated?: boolean;
}) {
  const [query, setQuery] = useState("");
  const [visibilityFilter, setVisibilityFilter] = useState("all");
  const [collapsedSections, setCollapsedSections] = useState<
    Record<string, boolean>
  >({ deprecated: true });
  const selected = useMemo(
    () =>
      new Set(
        Object.entries(value ?? {})
          .filter(([, levels]) => levels.length > 0)
          .map(([modelId]) => modelId),
      ),
    [value],
  );
  const fast = useMemo(() => new Set(fastModels ?? []), [fastModels]);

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
    const unavailableRows = Object.keys(value ?? {})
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

  // The Fireworks-hosted section is labeled "Open Source" in the picker as a
  // display convention; the backend provider identity stays "fireworks".
  const SECTION_LABEL_OVERRIDES: Record<string, string> = {
    fireworks: "Open Source",
  };
  const SECTION_ORDER: Record<string, number> = {
    fireworks: 0,
    openai: 1,
    anthropic: 2,
    meta: 3,
  };
  const sectionRank = (key: string) => SECTION_ORDER[key] ?? 99;

  const filteredRows = useMemo(() => {
    const normalizedQuery = query.trim().toLowerCase();
    return rows.filter(({ model, providerLabel }) => {
      if (visibilityFilter === "selected" && !selected.has(model.id)) {
        return false;
      }
      if (!normalizedQuery) return true;
      // Include the display section label (e.g. "Open Source" for Fireworks)
      // so searching by the visible section name finds those models.
      const displayLabel = SECTION_LABEL_OVERRIDES[model.provider] ?? providerLabel;
      return [
        model.id,
        modelDisplayName(model),
        providerLabel,
        displayLabel,
        modelCostLabel(model),
        modelThinkingLevelsLabel(model),
      ].some((term) => term.toLowerCase().includes(normalizedQuery));
    });
  }, [query, rows, selected, visibilityFilter]);

  const sections = useMemo<ModelSection[]>(() => {
    const byProvider = new Map<string, ModelRow[]>();
    const deprecated: ModelRow[] = [];
    for (const row of filteredRows) {
      if (row.unavailable) {
        const list = byProvider.get("unavailable") ?? [];
        list.push(row);
        byProvider.set("unavailable", list);
        continue;
      }
      if (row.model.deprecated) {
        deprecated.push(row);
        continue;
      }
      const list = byProvider.get(row.model.provider) ?? [];
      list.push(row);
      byProvider.set(row.model.provider, list);
    }
    // Sort models within each bucket by output token cost descending.
    for (const [, list] of byProvider) {
      list.sort((a, b) => b.model.cost.output - a.model.cost.output);
    }
    deprecated.sort((a, b) => b.model.cost.output - a.model.cost.output);
    const providerSections: ModelSection[] = [];
    for (const group of groups) {
      const list = byProvider.get(group.provider);
      if (list && list.length > 0) {
        providerSections.push({
          key: group.provider,
          label: SECTION_LABEL_OVERRIDES[group.provider] ?? group.provider_label,
          provider: group.provider,
          rows: list,
          deprecated: false,
        });
      }
    }
    // Any provider bucket that is not a known catalog group (e.g. custom
    // providers) still needs to render.
    for (const [provider, list] of byProvider) {
      if (provider === "unavailable") continue;
      if (groups.some((group) => group.provider === provider)) continue;
      if (list.length > 0) {
        providerSections.push({
          key: provider,
          label: list[0]?.providerLabel ?? provider,
          provider,
          rows: list,
          deprecated: false,
        });
      }
    }
    if (byProvider.has("unavailable")) {
      const list = byProvider.get("unavailable")!;
      if (list.length > 0) {
        providerSections.push({
          key: "unavailable",
          label: "Unavailable",
          provider: "unavailable",
          rows: list,
          deprecated: false,
        });
      }
    }
    if (deprecated.length > 0) {
      providerSections.push({
        key: "deprecated",
        label: "Deprecated",
        provider: "deprecated",
        rows: deprecated,
        deprecated: true,
      });
    }
    return providerSections.sort(
      (a, b) => sectionRank(a.key) - sectionRank(b.key),
    );
  }, [filteredRows, groups]);

  // "Select Shown" should only operate on visible, non-deprecated rows —
  // deprecated models live in a collapsed section and silently selecting
  // them would be surprising.
  const selectableShownRows = filteredRows.filter(
    ({ model, unavailable }) =>
      !model.deprecated &&
      (selected.has(model.id) ||
        (!unavailable &&
          (model.supported_thinking_levels == null ||
            Boolean(model.supported_thinking_levels.length)))),
  );
  const shownIds = selectableShownRows.map(({ model }) => model.id);
  const shownSelectedCount = shownIds.filter((modelId) =>
    selected.has(modelId),
  ).length;
  const allShownSelected =
    shownIds.length > 0 && shownSelectedCount === shownIds.length;

  const toggle = (model: RouterModel) => {
    if (readonly || !value || !onChange || !onFastModelsChange) return;
    const next = { ...value };
    if (selected.has(model.id)) {
      delete next[model.id];
      onFastModelsChange((fastModels ?? []).filter((modelId) => modelId !== model.id));
    } else if (model.supported_thinking_levels == null) {
      next[model.id] = THINKING_LEVEL_OPTIONS.map((level) => level.value);
    } else if (model.supported_thinking_levels.length) {
      next[model.id] = [...model.supported_thinking_levels];
    }
    onChange(next);
  };

  const toggleFast = (model: RouterModel) => {
    if (readonly || !onFastModelsChange || !fastModels) return;
    if (!selected.has(model.id) || !model.supports_fast_mode) return;
    onFastModelsChange(
      fast.has(model.id)
        ? fastModels.filter((modelId) => modelId !== model.id)
        : [...fastModels, model.id],
    );
  };

  const toggleLevel = (model: RouterModel, level: ReasoningEffort) => {
    if (readonly || !value || !onChange || !onFastModelsChange) return;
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
      onFastModelsChange((fastModels ?? []).filter((modelId) => modelId !== model.id));
    } else {
      next[model.id] = THINKING_LEVEL_OPTIONS.map((option) => option.value).filter(
        (candidate) => enabled.has(candidate),
      );
    }
    onChange(next);
  };

  const toggleShown = () => {
    if (readonly || !value || !onChange || !onFastModelsChange) return;
    const next = { ...value };
    const nextFast = new Set(fastModels ?? []);
    for (const { model, unavailable } of selectableShownRows) {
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
    onFastModelsChange((fastModels ?? []).filter((modelId) => nextFast.has(modelId)));
  };

  // Auto-expand the Deprecated section when a search query is active so
  // matches are visible instead of trapped in a collapsed bucket.
  const hasSearchQuery = query.trim().length > 0 || autoExpandDeprecated;
  const sectionCollapsed = (key: string) => {
    if (key === "deprecated" && hasSearchQuery) return false;
    return collapsedSections[key] ?? false;
  };

  const toggleSection = (key: string) => {
    setCollapsedSections((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  return (
    <div className="space-y-3">
      {readonly ? null : (
        <div className="grid gap-2 lg:grid-cols-[minmax(16rem,1fr)_11rem]">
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
      )}

      {readonly ? null : (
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
      )}

      <div className="space-y-3">
        {sections.map((section) => (
          <ModelSectionTable
            key={section.key}
            section={section}
            value={value}
            selected={selected}
            fast={fast}
            collapsed={sectionCollapsed(section.key)}
            onToggleCollapsed={() => toggleSection(section.key)}
            onToggle={toggle}
            onToggleFast={toggleFast}
            onToggleLevel={toggleLevel}
            disabled={disabled}
            readonly={readonly}
            modelHref={modelHref}
          />
        ))}
        {filteredRows.length === 0 ? (
          <div className="border border-border py-8 text-center text-sm text-muted-foreground">
            No Models Match These Filters.
          </div>
        ) : null}
      </div>
    </div>
  );
}

function ModelSectionTable({
  section,
  value,
  selected,
  fast,
  collapsed,
  onToggleCollapsed,
  onToggle,
  onToggleFast,
  onToggleLevel,
  disabled,
  readonly,
  modelHref,
}: {
  section: ModelSection;
  value?: Record<string, ReasoningEffort[]>;
  selected: Set<string>;
  fast: Set<string>;
  collapsed: boolean;
  onToggleCollapsed: () => void;
  onToggle: (model: RouterModel) => void;
  onToggleFast: (model: RouterModel) => void;
  onToggleLevel: (model: RouterModel, level: ReasoningEffort) => void;
  disabled?: boolean;
  readonly?: boolean;
  modelHref?: (modelId: string) => string;
}) {
  const sectionSelectedCount = section.rows.filter((row) =>
    selected.has(row.model.id),
  ).length;
  const ChevronIcon = collapsed ? ChevronRight : ChevronDown;

  return (
    <div
      className={cn(
        "overflow-hidden border border-border",
        section.deprecated && "border-dashed",
      )}
    >
      <button
        type="button"
        onClick={onToggleCollapsed}
        className={cn(
          "flex w-full items-center justify-between gap-3 border-b bg-muted/20 px-3 py-2 text-left transition-colors hover:bg-muted/40",
          section.deprecated ? "border-dashed border-border" : "border-border",
        )}
        aria-expanded={!collapsed}
      >
        <span className="flex items-center gap-2 text-sm font-medium text-foreground">
          <ChevronIcon className="h-4 w-4 text-muted-foreground" />
          {section.label}
          <span className="text-xs font-normal text-muted-foreground">
            {readonly
              ? `${section.rows.length} Models`
              : `${sectionSelectedCount}/${section.rows.length} Selected`}
          </span>
          {section.deprecated ? (
            <span className="border border-border px-1.5 py-0.5 text-[10px] uppercase tracking-widest text-muted-foreground">
              Deprecated
            </span>
          ) : null}
        </span>
      </button>
      {collapsed ? null : (
        <div className="overflow-x-auto">
          <table
            className={cn(
              "w-full border-collapse text-left text-sm",
              readonly ? "min-w-[80rem]" : "min-w-[94rem]",
            )}
          >
            <thead className="border-b border-border text-xs uppercase tracking-widest text-muted-foreground">
              <tr>
                {readonly ? null : <th className="w-10 px-3 py-2 font-medium" />}
                <th className="min-w-64 px-3 py-2 font-medium">Model</th>
                {readonly ? null : (
                  <th className="w-20 px-2 py-2 text-center font-medium">Fast</th>
                )}
                {THINKING_LEVEL_OPTIONS.map((level) => (
                  <th
                    key={level.value}
                    className="w-24 px-2 py-2 text-center font-medium"
                  >
                    {level.label}
                  </th>
                ))}
                <th className="w-24 border-l border-border px-4 py-2 font-medium whitespace-nowrap">Input /M</th>
                <th className="w-32 px-3 py-2 font-medium whitespace-nowrap">Cached Input /M</th>
                <th className="w-24 px-3 py-2 font-medium whitespace-nowrap">Output /M</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {section.rows.map(({ model, unavailable }) => {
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
                const modelCellContent = (
                  <>
                    <span className="block truncate text-foreground">
                      {displayName}
                    </span>
                    <code className="block truncate text-xs text-muted-foreground">
                      {model.id}
                    </code>
                  </>
                );
                return (
                  <tr
                    key={model.id}
                    className={cn(
                      "transition-colors hover:bg-muted/20",
                      modelSelected && "bg-muted/20",
                    )}
                  >
                    {readonly ? null : (
                      <td className="px-3 py-2">
                        <Checkbox
                          checked={modelSelected}
                          onChange={() => onToggle(model)}
                          disabled={
                            disabled ||
                            (!modelSelected &&
                              (unavailable ||
                                model.supported_thinking_levels?.length === 0))
                          }
                          aria-label={`${modelSelected ? "Remove" : "Add"} ${displayName}`}
                        />
                      </td>
                    )}
                    <td className="px-3 py-2" title={model.id}>
                      {readonly ? (
                        modelHref ? (
                          <a
                            href={modelHref(model.id)}
                            className="block w-full text-left"
                          >
                            {modelCellContent}
                          </a>
                        ) : (
                          <span className="block w-full">
                            {modelCellContent}
                          </span>
                        )
                      ) : (
                        <button
                          type="button"
                          onClick={() => onToggle(model)}
                          disabled={
                            disabled ||
                            (!modelSelected &&
                              (unavailable ||
                                model.supported_thinking_levels?.length === 0))
                          }
                          className="block w-full text-left disabled:cursor-not-allowed"
                        >
                          {modelCellContent}
                        </button>
                      )}
                    </td>
                    {readonly ? null : (
                      <td className="px-2 py-2 text-center">
                        {!unavailable && model.supports_fast_mode ? (
                          <Checkbox
                            checked={fastEnabled}
                            onChange={() => onToggleFast(model)}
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
                    )}
                    {!unavailable ? (
                      THINKING_LEVEL_OPTIONS.map((level) => {
                        const levelSupported = supported.has(level.value);
                        const levelEnabled = readonly
                          ? false
                          : (value ?? {})[model.id]?.includes(level.value) ?? false;
                        const capabilityLabel = `${displayName} ${
                          levelSupported ? "supports" : "does not support"
                        } ${level.label}`;
                        return (
                          <td key={level.value} className="px-2 py-2 text-center">
                            {readonly ? (
                              levelSupported ? (
                                <Check className="mx-auto h-4 w-4 text-foreground" />
                              ) : (
                                <Minus className="mx-auto h-4 w-4 text-muted-foreground/30" />
                              )
                            ) : levelSupported ? (
                              <Checkbox
                                checked={levelEnabled}
                                onChange={() => onToggleLevel(model, level.value)}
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
                        className="whitespace-nowrap border-l border-border px-4 py-2 text-xs text-muted-foreground"
                      >
                        Unavailable
                      </td>
                    ) : (
                      <>
                        <td className="whitespace-nowrap border-l border-border px-4 py-2 text-xs tabular-nums text-foreground">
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
        </div>
      )}
    </div>
  );
}
