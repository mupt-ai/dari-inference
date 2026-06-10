import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { Search } from "lucide-react";

import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import type { EvalSummary } from "@/lib/auth";
import { formatScoreRange } from "@/lib/evalScoreRange";

const ROUTER_EVAL_IMPORTS_MAX_COUNT = 10;
type EvalGroupKind = "organization" | "global";
type EvalGroup = {
  kind: EvalGroupKind;
  label: string;
  items: EvalSummary[];
};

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
  const selected = useMemo(() => new Set(value), [value]);
  const importLimitReached = selected.size >= ROUTER_EVAL_IMPORTS_MAX_COUNT;
  const groups = useMemo(() => {
    const q = query.trim().toLowerCase();
    const matching = q ? evals.filter((item) => evalMatchesQuery(item, q)) : evals;
    return [
      {
        kind: "organization",
        label: "Your Evals",
        items: matching.filter((item) => item.visibility === "organization"),
      },
      {
        kind: "global",
        label: "Public Evals",
        items: matching.filter((item) => item.visibility === "global"),
      },
    ] satisfies EvalGroup[];
  }, [evals, query]);

  const toggle = (evalId: string) => {
    const next = new Set(selected);
    if (next.has(evalId)) {
      next.delete(evalId);
    } else if (next.size < ROUTER_EVAL_IMPORTS_MAX_COUNT) {
      next.add(evalId);
    }
    onChange([...next]);
  };

  return (
    <div className="space-y-3">
      {evals.length > 0 ? (
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between sm:gap-3">
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
            <Input
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Filter evals..."
              aria-label="Filter evals"
              className="pl-9"
              disabled={disabled}
            />
          </div>
          <span className="shrink-0 text-xs text-muted-foreground">
            {value.length}/{ROUTER_EVAL_IMPORTS_MAX_COUNT} selected
          </span>
        </div>
      ) : null}
      <p className="text-xs text-muted-foreground">
        Attach up to {ROUTER_EVAL_IMPORTS_MAX_COUNT} scorecards. Only rows whose{" "}
        <code className="font-mono text-foreground">model_id</code> matches an
        enabled model are used by the router.
      </p>
      {importLimitReached ? (
        <p id="router-eval-import-limit" className="text-xs text-muted-foreground">
          Selection limit reached. Remove an eval before attaching another.
        </p>
      ) : null}

      <div className="max-h-72 space-y-4 overflow-y-auto pr-1">
        {evals.length > 0 && groups.every((group) => group.items.length === 0) ? (
          <div className="py-6 text-center text-sm text-muted-foreground">
            No evals match "{query}".
          </div>
        ) : (
          groups.map((group) => {
            const isEmptyUserGroup =
              group.kind === "organization" && group.items.length === 0;
            if (group.items.length === 0 && !isEmptyUserGroup) return null;
            return (
              <div key={group.label} className="space-y-2.5">
                <div className="border-b border-border pb-2 text-sm font-medium">
                  {group.label}
                </div>
                {isEmptyUserGroup ? (
                  <p className="text-sm text-muted-foreground">
                    No eval scorecards yet. Create one from{" "}
                    <Link
                      to="/evals"
                      className="text-foreground underline underline-offset-2"
                    >
                      Evals
                    </Link>{" "}
                    and import it into this router.
                  </p>
                ) : (
                  <div className="grid gap-2 md:grid-cols-2">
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
                )}
              </div>
            );
          })
        )}
      </div>
    </div>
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
        <span className="mt-1 block truncate text-xs text-muted-foreground">
          {formatScoreRange(item.min_score, item.max_score)} · {item.row_count} rows
        </span>
      </span>
      <span className="shrink-0 rounded border border-border bg-background/70 px-1.5 py-0.5 text-[11px] text-muted-foreground">
        {evalSourceLabel(item)}
      </span>
    </label>
  );
}

function evalMatchesQuery(item: EvalSummary, query: string): boolean {
  return [
    item.id,
    item.name,
    item.description ?? "",
    String(item.min_score),
    String(item.max_score),
    item.visibility,
    item.source_kind,
    evalSourceLabel(item),
  ].some((term) => term.toLowerCase().includes(query));
}

function evalSourceLabel(item: EvalSummary): string {
  return item.source_kind === "dari_curated" ? "Dari" : "Uploaded";
}
