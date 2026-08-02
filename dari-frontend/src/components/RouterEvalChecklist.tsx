import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { Search, X } from "lucide-react";

import { TabButton } from "@/components/TabButton";
import { HelpTooltip } from "@/components/EvalFormSections";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import type { EvalSummary } from "@/lib/auth";
import { formatScoreRange } from "@/lib/evalScoreRange";
import { buildEvalGroups, type EvalGroup } from "@/lib/routerEvalGroups";

const ROUTER_EVAL_IMPORTS_MAX_COUNT = 10;

type EvalTab = "your" | "public";

export function RouterEvalChecklist({
  evals,
  value,
  onChange,
  disabled,
}: {
  evals: EvalSummary[];
  value: string[];
  onChange: (next: string[]) => void;
  disabled?: boolean;
}) {
  const [query, setQuery] = useState("");
  const [activeTab, setActiveTab] = useState<EvalTab>(() => {
    const hasYourEvals = evals.some((item) => item.organization_id !== null);
    const hasPublicEvals = evals.some((item) => item.organization_id === null);
    return hasYourEvals || !hasPublicEvals ? "your" : "public";
  });
  const selected = useMemo(() => new Set(value), [value]);
  const importLimitReached = selected.size >= ROUTER_EVAL_IMPORTS_MAX_COUNT;
  const evalsById = useMemo(
    () => new Map(evals.map((item) => [item.id, item])),
    [evals]
  );
  const groups = useMemo(() => buildEvalGroups(evals, query), [evals, query]);

  const yourGroup = groups.find((group) => group.kind === "organization")!;
  const publicGroup = groups.find((group) => group.kind === "global")!;

  const activeGroup = activeTab === "your" ? yourGroup : publicGroup;
  const showSourceSections =
    activeGroup.kind === "global" &&
    activeGroup.sourceGroups.some((group) => group.name !== null);
  const selectedItems = useMemo(() => {
    const seen = new Set<string>();
    return value.flatMap((evalId) => {
      if (seen.has(evalId)) return [];
      seen.add(evalId);
      return [{ id: evalId, name: evalsById.get(evalId)?.name ?? evalId }];
    });
  }, [evalsById, value]);

  const toggle = (evalId: string) => {
    const next = new Set(selected);
    if (next.has(evalId)) {
      next.delete(evalId);
    } else if (next.size < ROUTER_EVAL_IMPORTS_MAX_COUNT) {
      next.add(evalId);
    }
    onChange([...next]);
  };

  const removeSelected = (evalId: string) => {
    onChange(value.filter((selectedEvalId) => selectedEvalId !== evalId));
  };

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between gap-3">
        <div className="inline-flex items-center gap-1.5 text-sm font-medium">
          <span>Evals</span>
          <HelpTooltip label="Evals Help">
            Pick evals that are important to your task. The router uses them to
            inform routing decisions.
          </HelpTooltip>
        </div>
        <span
          className={`shrink-0 text-xs ${
            importLimitReached ? "text-brand" : "text-muted-foreground"
          }`}
        >
          {value.length}/{ROUTER_EVAL_IMPORTS_MAX_COUNT} Selected
        </span>
      </div>

      {selectedItems.length > 0 ? (
        <div className="flex flex-wrap gap-1.5">
          {selectedItems.map((item) => (
            <span
              key={item.id}
              className="inline-flex max-w-full items-center gap-1 border border-border bg-muted/20 py-0.5 pl-2 pr-0.5 text-xs"
            >
              <span className="truncate">{item.name}</span>
              <button
                type="button"
                onClick={() => removeSelected(item.id)}
                disabled={disabled}
                aria-label={`Remove ${item.name}`}
                className="p-0.5 text-muted-foreground transition-colors hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50"
              >
                <X className="h-3 w-3" />
              </button>
            </span>
          ))}
        </div>
      ) : null}

      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-2 border-b border-border">
        <div className="flex gap-6">
          <TabButton
            active={activeTab === "your"}
            onClick={() => setActiveTab("your")}
          >
            {yourGroup.label}
          </TabButton>
          <TabButton
            active={activeTab === "public"}
            onClick={() => setActiveTab("public")}
          >
            {publicGroup.label}
          </TabButton>
        </div>
        <div className="relative mb-1.5 w-56 max-w-full">
          <Search className="pointer-events-none absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Filter Evals…"
            aria-label="Filter Evals"
            className="h-7 pl-7 text-xs"
            disabled={disabled}
          />
        </div>
      </div>

      {importLimitReached ? (
        <p id="router-eval-import-limit" className="text-xs text-muted-foreground">
          Selection limit reached. Remove an eval to add another.
        </p>
      ) : null}

      {activeGroup.items.length === 0 ? (
        <EmptyGroup group={activeGroup} query={query} />
      ) : showSourceSections ? (
        <div className="max-h-72 overflow-y-scroll border border-border">
          {activeGroup.sourceGroups.map((group, index) => (
            <div
              key={group.key}
              className={index > 0 ? "border-t border-border" : undefined}
            >
              <div className="sticky top-0 z-10 flex items-baseline justify-between gap-3 border-b border-border bg-muted px-3 py-1.5">
                <span className="text-[10px] uppercase tracking-widest text-muted-foreground">
                  {group.label}
                </span>
                <span className="text-[10px] text-muted-foreground">
                  {group.items.length}
                </span>
              </div>
              <div className="divide-y divide-border">
                {group.items.map((item) => (
                  <EvalChecklistItem
                    key={item.id}
                    item={item}
                    selected={selected.has(item.id)}
                    disabled={disabled}
                    limitReached={importLimitReached}
                    onToggle={toggle}
                  />
                ))}
              </div>
            </div>
          ))}
        </div>
      ) : (
        <div className="max-h-72 divide-y divide-border overflow-y-scroll border border-border">
          {activeGroup.items.map((item) => (
            <EvalChecklistItem
              key={item.id}
              item={item}
              selected={selected.has(item.id)}
              disabled={disabled}
              limitReached={importLimitReached}
              onToggle={toggle}
            />
          ))}
        </div>
      )}
    </div>
  );
}

function EmptyGroup({ group, query }: { group: EvalGroup; query: string }) {
  const trimmed = query.trim();
  if (trimmed && group.totalItems > 0) {
    return (
      <p className="text-sm text-muted-foreground">No matches for "{trimmed}".</p>
    );
  }
  if (group.kind === "global") {
    return (
      <p className="text-sm text-muted-foreground">
        No Public Evals are available yet.
      </p>
    );
  }
  return (
    <p className="text-sm text-muted-foreground">
      No evals yet.{" "}
      <Link to="/evals" className="text-foreground underline underline-offset-2">
        Create one
      </Link>
      .
    </p>
  );
}

function EvalChecklistItem({
  item,
  selected,
  disabled,
  limitReached,
  onToggle,
}: {
  item: EvalSummary;
  selected: boolean;
  disabled?: boolean;
  limitReached: boolean;
  onToggle: (evalId: string) => void;
}) {
  const atLimit = !selected && limitReached;
  const unavailable = disabled || atLimit;
  return (
    <label
      title={item.name}
      className={`flex min-w-0 items-start gap-2.5 px-3 py-2 text-sm transition-colors ${
        unavailable
          ? "cursor-not-allowed opacity-60"
          : "cursor-pointer hover:bg-muted/30"
      }`}
    >
      <Checkbox
        checked={selected}
        onChange={() => onToggle(item.id)}
        disabled={unavailable}
        aria-describedby={atLimit ? "router-eval-import-limit" : undefined}
        className="mt-0.5"
      />
      <span className="min-w-0 flex-1">
        <span className="flex items-baseline justify-between gap-3">
          <span className="truncate text-foreground">{item.name}</span>
          <span className="shrink-0 text-xs text-muted-foreground">
            {formatScoreRange(item.min_score, item.max_score)} ·{" "}
            {item.row_count} Rows
          </span>
        </span>
        {item.description ? (
          <span className="mt-0.5 block truncate text-xs text-muted-foreground">
            {item.description}
          </span>
        ) : null}
      </span>
    </label>
  );
}
