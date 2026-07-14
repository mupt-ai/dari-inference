import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { Search } from "lucide-react";

import { TabButton } from "@/components/TabButton";
import { HelpTooltip } from "@/components/EvalFormSections";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import type { EvalSummary } from "@/lib/auth";
import { formatEvalSourceKind } from "@/lib/evalSourceKind";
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
    const hasYourEvals = evals.some(
      (item) => item.visibility === "organization"
    );
    const hasPublicEvals = evals.some((item) => item.visibility === "global");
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
  const hiddenMatchingItemCount =
    activeGroup.matchingItemCount - activeGroup.items.length;
  const activeItemIds = useMemo(
    () => new Set(activeGroup.items.map((item) => item.id)),
    [activeGroup.items]
  );
  const hiddenSelectedItems = useMemo(() => {
    const seen = new Set<string>();
    return value.flatMap((evalId) => {
      if (seen.has(evalId) || activeItemIds.has(evalId)) return [];
      seen.add(evalId);
      const item = evalsById.get(evalId);
      return [{ id: evalId, name: item?.name ?? evalId }];
    });
  }, [activeItemIds, evalsById, value]);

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
        <span className="shrink-0 text-xs text-muted-foreground">
          {value.length}/{ROUTER_EVAL_IMPORTS_MAX_COUNT} Selected
        </span>
      </div>
      <div className="relative max-w-sm">
        <Search className="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
        <Input
          type="search"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Filter Evals…"
          aria-label="Filter Evals"
          className="h-8 pl-8 text-sm"
          disabled={disabled}
        />
      </div>

      <div className="flex gap-6 border-b border-border">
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

      {importLimitReached ? (
        <p id="router-eval-import-limit" className="text-xs text-muted-foreground">
          Selection limit reached. Remove a selected eval before attaching
          another.
        </p>
      ) : null}

      {hiddenSelectedItems.length > 0 ? (
        <HiddenSelectedEvals
          items={hiddenSelectedItems}
          disabled={disabled}
          onRemove={removeSelected}
        />
      ) : null}

      {hiddenMatchingItemCount > 0 ? (
        <p className="text-xs text-muted-foreground">
          Showing the first {activeGroup.items.length} of{" "}
          {activeGroup.matchingItemCount}
          {query.trim() ? " matches" : " evals"}.{" "}
          {query.trim()
            ? "Refine your search to narrow the list."
            : "Search to find other evals."}
        </p>
      ) : null}

      {activeGroup.items.length === 0 ? (
        <EmptyGroup group={activeGroup} query={query} />
      ) : (
        <div className="grid gap-2 md:grid-cols-3">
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

function HiddenSelectedEvals({
  items,
  disabled,
  onRemove,
}: {
  items: { id: string; name: string }[];
  disabled?: boolean;
  onRemove: (evalId: string) => void;
}) {
  return (
    <div className="rounded border border-border bg-muted/20 p-2">
      <div className="text-xs font-medium text-muted-foreground">
        Selected Evals Not Shown
      </div>
      <div className="mt-2 flex flex-wrap gap-2">
        {items.map((item) => (
          <span
            key={item.id}
            className="inline-flex max-w-full items-center gap-1 rounded border border-border bg-background px-2 py-1 text-xs text-muted-foreground"
          >
            <span className="truncate text-foreground">{item.name}</span>
            <button
              type="button"
              onClick={() => onRemove(item.id)}
              disabled={disabled}
              className="font-medium text-muted-foreground underline-offset-2 hover:text-foreground hover:underline disabled:cursor-not-allowed disabled:opacity-50"
              aria-label={`Remove ${item.name}`}
            >
              Remove
            </button>
          </span>
        ))}
      </div>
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
      className={`group/eval flex min-w-0 items-start gap-2 rounded border border-border bg-muted/10 p-2 text-sm ${
        unavailable
          ? "cursor-not-allowed opacity-60"
          : "cursor-pointer hover:border-brand/50"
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
        <span className="block truncate text-foreground">{item.name}</span>
        <span className="mt-1 block text-xs text-muted-foreground">
          {item.description ? (
            <span className="line-clamp-2">{item.description}</span>
          ) : (
            <span className="block truncate">
              {formatScoreRange(item.min_score, item.max_score)} ·{" "}
              {item.row_count} Rows
            </span>
          )}
        </span>
      </span>
      <span className="shrink-0 rounded border border-border bg-background/70 px-1.5 py-0.5 text-[11px] text-muted-foreground">
        {formatEvalSourceKind(item.source_kind)}
      </span>
    </label>
  );
}
