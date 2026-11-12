import { useId, useMemo, useState, type FormEvent } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { ChevronRight, Filter, Search, X } from "lucide-react";

import { HelpTooltip } from "@/components/EvalFormSections";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  DIALOG_CONTENT_CLASS,
  DIALOG_OVERLAY_CLASS,
} from "@/components/ui/dialog-classes";
import { Input } from "@/components/ui/input";
import type { EvalSummary } from "@/lib/auth";
import {
  evalMatchesModelFilter,
  type EvalFilterModelGroup,
  type EvalModelFilter,
} from "@/lib/evalModelFilter";
import {
  REASONING_EFFORTS,
  thinkingLevelLabel,
  type ReasoningEffort,
} from "@/lib/reasoning";
import { cn } from "@/lib/utils";

export function EvalModelFilterDialog({
  value,
  onChange,
  groups,
  evals,
  className,
}: {
  value: EvalModelFilter;
  onChange: (value: EvalModelFilter) => void;
  groups: EvalFilterModelGroup[];
  evals: EvalSummary[];
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [draft, setDraft] = useState<EvalModelFilter>(value);
  const [collapsedGroups, setCollapsedGroups] = useState<Set<string>>(new Set());
  const searchId = useId();
  const activeCount = Object.keys(value).length;
  const triggerLabel =
    activeCount === 0
      ? "Filter Evals by Model"
      : `Filter Evals by Model (${activeCount} Selected)`;

  const visibleGroups = useMemo(() => {
    const normalizedQuery = query.trim().toLowerCase();
    if (!normalizedQuery) return groups;
    return groups
      .map((group) => ({
        ...group,
        models: group.label.toLowerCase().includes(normalizedQuery)
          ? group.models
          : group.models.filter((model) =>
              model.id.toLowerCase().includes(normalizedQuery),
            ),
      }))
      .filter((group) => group.models.length > 0);
  }, [groups, query]);
  const modelsById = useMemo(
    () =>
      new Map(
        groups.flatMap((group) =>
          group.models.map((model) => [
            model.id,
            { ...model, groupLabel: group.label },
          ]),
        ),
      ),
    [groups],
  );
  const selectedModelIds = Object.keys(draft);
  const matchCount = evals.filter((item) =>
    evalMatchesModelFilter(item, draft),
  ).length;

  const handleOpenChange = (nextOpen: boolean) => {
    if (nextOpen) {
      setDraft(value);
      setQuery("");
      setCollapsedGroups(new Set());
    }
    setOpen(nextOpen);
  };

  const toggleGroup = (groupKey: string) =>
    setCollapsedGroups((current) => {
      const next = new Set(current);
      if (!next.delete(groupKey)) next.add(groupKey);
      return next;
    });

  const toggleModel = (modelId: string) =>
    setDraft((current) => {
      if (!(modelId in current)) return { ...current, [modelId]: [] };
      const { [modelId]: _removed, ...rest } = current;
      return rest;
    });

  const toggleLevel = (modelId: string, level: ReasoningEffort) =>
    setDraft((current) => {
      const levels = new Set(current[modelId] ?? []);
      if (levels.has(level)) levels.delete(level);
      else levels.add(level);
      return {
        ...current,
        [modelId]: REASONING_EFFORTS.filter((item) => levels.has(item)),
      };
    });

  const apply = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    onChange(draft);
    setOpen(false);
  };

  return (
    <DialogPrimitive.Root open={open} onOpenChange={handleOpenChange}>
      <DialogPrimitive.Trigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          aria-label={triggerLabel}
          title={triggerLabel}
          // Borderless like the tabs beside it. The margins place the drawn
          // funnel, not its hit area: flush with the row's left edge, and the
          // normal tab gap away from the first tab.
          className={cn(
            "-ml-[9px] -mr-2 size-8 shrink-0 p-0 text-muted-foreground hover:bg-transparent hover:text-foreground",
            activeCount > 0 && "text-brand hover:text-brand",
            className,
          )}
        >
          <Filter className="size-4" aria-hidden="true" />
        </Button>
      </DialogPrimitive.Trigger>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className={DIALOG_OVERLAY_CLASS} />
        <DialogPrimitive.Content
          aria-describedby={undefined}
          className={cn(
            DIALOG_CONTENT_CLASS,
            "flex h-[min(52rem,calc(100dvh-3rem))] w-[calc(100vw-2rem)] max-w-6xl flex-col overflow-hidden border border-border",
          )}
        >
          <div className="flex items-center justify-between gap-4">
            <div className="inline-flex min-w-0 items-center gap-1.5">
              <DialogPrimitive.Title className="text-base font-medium text-foreground">
                Filter Evals by Model
              </DialogPrimitive.Title>
              <HelpTooltip label="About Filter Evals by Model">
                Show evals that score every selected model. Pick thinking
                levels to require a score at any of them.
              </HelpTooltip>
            </div>
            <DialogPrimitive.Close asChild>
              <button
                type="button"
                aria-label="Close"
                className="-my-1 -mr-2 inline-flex size-8 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                <X className="size-4" />
              </button>
            </DialogPrimitive.Close>
          </div>

          <form onSubmit={apply} className="flex min-h-0 flex-1 flex-col">
            <div className="mt-5 grid min-h-0 flex-1 overflow-y-auto border-y border-border md:grid-cols-2 md:overflow-hidden">
              <section className="min-w-0 py-4 md:flex md:min-h-0 md:flex-col md:pr-5">
                <label htmlFor={searchId} className="sr-only">
                  Search Models
                </label>
                <div className="relative">
                  <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
                  <Input
                    id={searchId}
                    type="search"
                    value={query}
                    onChange={(event) => {
                      setQuery(event.target.value);
                      // A search should never hide its matches in a collapsed group.
                      setCollapsedGroups(new Set());
                    }}
                    // Enter confirms a search, not the dialog: without this
                    // it would submit the form, applying and closing.
                    onKeyDown={(event) => {
                      if (event.key === "Enter") event.preventDefault();
                    }}
                    placeholder="Search Models or Providers…"
                    className="pl-9"
                    autoFocus
                  />
                </div>

                <div className="mt-3 max-h-96 divide-y divide-border overflow-y-auto [scrollbar-width:none] md:min-h-0 md:max-h-none md:flex-1 [&::-webkit-scrollbar]:hidden">
                  {visibleGroups.length ? (
                    visibleGroups.map((group) => (
                      <ModelGroup
                        key={group.key}
                        group={group}
                        expanded={!collapsedGroups.has(group.key)}
                        onToggle={() => toggleGroup(group.key)}
                        selected={draft}
                        onToggleModel={toggleModel}
                      />
                    ))
                  ) : (
                    <p className="px-3 py-8 text-center text-sm text-muted-foreground">
                      No Models Found.
                    </p>
                  )}
                </div>
              </section>

              <section className="min-w-0 border-t border-border py-4 md:flex md:min-h-0 md:flex-col md:border-l md:border-t-0 md:pl-5">
                <div className="flex items-center justify-between gap-3 text-xs">
                  <h3 className="font-medium text-foreground">
                    Selected ({selectedModelIds.length})
                  </h3>
                  <button
                    type="button"
                    onClick={() => setDraft({})}
                    disabled={selectedModelIds.length === 0}
                    className="text-foreground hover:text-brand focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-40"
                  >
                    Clear
                  </button>
                </div>
                <div className="mt-3 space-y-2 overflow-y-auto [scrollbar-width:none] md:min-h-0 md:flex-1 [&::-webkit-scrollbar]:hidden">
                  {selectedModelIds.length ? (
                    selectedModelIds.map((modelId) => (
                      <SelectedModel
                        key={modelId}
                        modelId={modelId}
                        // A model from a shared link may not be scored by any
                        // visible eval; it then shows as its bare id.
                        groupLabel={modelsById.get(modelId)?.groupLabel ?? null}
                        label={modelsById.get(modelId)?.label ?? modelId}
                        // Levels from a shared link stay removable even when
                        // no visible eval scores them.
                        availableLevels={REASONING_EFFORTS.filter(
                          (level) =>
                            modelsById.get(modelId)?.thinkingLevels.includes(level) ||
                            draft[modelId].includes(level),
                        )}
                        selectedLevels={draft[modelId]}
                        onToggleLevel={(level) => toggleLevel(modelId, level)}
                        onClearLevels={() =>
                          setDraft((current) => ({ ...current, [modelId]: [] }))
                        }
                        onRemove={() => toggleModel(modelId)}
                      />
                    ))
                  ) : (
                    <p className="px-3 py-8 text-center text-sm text-muted-foreground text-pretty">
                      Select models from the list, then narrow each one to
                      specific thinking levels here.
                    </p>
                  )}
                </div>
              </section>
            </div>

            <div className="mt-5 flex shrink-0 flex-wrap items-center justify-between gap-3">
              <p
                className="text-xs text-muted-foreground tabular-nums"
                aria-live="polite"
              >
                Matches {matchCount} of {evals.length}{" "}
                {evals.length === 1 ? "Eval" : "Evals"}
              </p>
              <div className="flex gap-2">
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => setOpen(false)}
                >
                  Cancel
                </Button>
                <Button type="submit">Apply</Button>
              </div>
            </div>
          </form>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

function ModelGroup({
  group,
  expanded,
  onToggle,
  selected,
  onToggleModel,
}: {
  group: EvalFilterModelGroup;
  expanded: boolean;
  onToggle: () => void;
  selected: EvalModelFilter;
  onToggleModel: (modelId: string) => void;
}) {
  return (
    // A div group rather than a fieldset: a fieldset's divider border would be
    // drawn through its legend.
    <div role="group" aria-label={group.label} className="py-1">
      <div className="sticky top-0 z-10 bg-card">
        <button
          type="button"
          onClick={onToggle}
          aria-expanded={expanded}
          className="flex w-full items-center justify-between gap-3 py-2 text-xs text-faint transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring"
        >
          <span className="truncate">{group.label}</span>
          <ChevronRight
            aria-hidden="true"
            className={cn(
              "size-3.5 shrink-0 transition-transform",
              expanded && "rotate-90",
            )}
          />
        </button>
      </div>
      {expanded ? (
        <div className="grid gap-x-2 gap-y-1 pb-2 sm:grid-cols-2">
          {group.models.map((model) => {
            const checked = model.id in selected;
            return (
              <label
                key={model.id}
                title={model.id}
                className={cn(
                  "grid cursor-pointer grid-cols-[1rem_minmax(0,1fr)_auto] items-center gap-3 px-3 py-2 hover:bg-accent/60",
                  checked && "bg-accent",
                )}
              >
                <Checkbox
                  checked={checked}
                  onChange={() => onToggleModel(model.id)}
                />
                <span className="min-w-0 break-words text-xs text-foreground">
                  {model.label}
                </span>
                <span className="text-xs tabular-nums text-muted-foreground">
                  {model.evalCount} {model.evalCount === 1 ? "Eval" : "Evals"}
                </span>
              </label>
            );
          })}
        </div>
      ) : null}
    </div>
  );
}

function SelectedModel({
  modelId,
  groupLabel,
  label,
  availableLevels,
  selectedLevels,
  onToggleLevel,
  onClearLevels,
  onRemove,
}: {
  modelId: string;
  groupLabel: string | null;
  label: string;
  availableLevels: ReasoningEffort[];
  selectedLevels: ReasoningEffort[];
  onToggleLevel: (level: ReasoningEffort) => void;
  onClearLevels: () => void;
  onRemove: () => void;
}) {
  return (
    <div className="border border-border p-3">
      <div className="flex items-center justify-between gap-3">
        <span className="flex min-w-0 items-baseline gap-2" title={modelId}>
          {groupLabel ? (
            <span className="shrink-0 text-xs text-faint">
              {groupLabel}
            </span>
          ) : null}
          <span className="min-w-0 break-words text-sm text-foreground">
            {label}
          </span>
        </span>
        <button
          type="button"
          onClick={onRemove}
          aria-label={`Remove ${modelId}`}
          className="-m-1.5 inline-flex size-8 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          <X className="size-3.5" />
        </button>
      </div>
      {availableLevels.length ? (
        <div className="mt-2 max-w-full overflow-x-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
          <div
            role="group"
            aria-label={`Thinking Levels for ${modelId}`}
            // Any Level stands apart from the specific levels, by the same
            // gap as the card's own padding.
            className="inline-flex gap-3 text-xs"
          >
            <LevelButton
              selected={selectedLevels.length === 0}
              onClick={onClearLevels}
              className="border border-border"
            >
              Any Level
            </LevelButton>
            <div className="inline-flex divide-x divide-border overflow-hidden rounded-md border border-input">
              {availableLevels.map((level) => (
                <LevelButton
                  key={level}
                  selected={selectedLevels.includes(level)}
                  onClick={() => onToggleLevel(level)}
                >
                  {thinkingLevelLabel(level)}
                </LevelButton>
              ))}
            </div>
          </div>
        </div>
      ) : (
        <p className="mt-1 text-xs text-muted-foreground">
          {groupLabel
            ? "Scored without thinking levels."
            : "Not scored by any visible eval."}
        </p>
      )}
    </div>
  );
}

function LevelButton({
  selected,
  onClick,
  className,
  children,
}: {
  selected: boolean;
  onClick: () => void;
  className?: string;
  children: string;
}) {
  return (
    <button
      type="button"
      aria-pressed={selected}
      onClick={onClick}
      className={cn(
        "shrink-0 whitespace-nowrap px-2.5 py-1 transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring",
        selected
          ? "bg-foreground/15 text-foreground"
          : "text-muted-foreground hover:bg-accent hover:text-foreground",
        className,
      )}
    >
      {children}
    </button>
  );
}
