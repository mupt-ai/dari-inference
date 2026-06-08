import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { Search } from "lucide-react";

import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import type { EvalSummary } from "@/lib/auth";

const ROUTER_EVAL_IMPORTS_MAX_COUNT = 10;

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
  const groups = useMemo(() => {
    const q = query.trim().toLowerCase();
    const matching = q
      ? evals.filter(
          (item) =>
            item.name.toLowerCase().includes(q) ||
            item.metric_name.toLowerCase().includes(q)
        )
      : evals;
    return [
      {
        label: "Your evals",
        items: matching.filter((item) => item.visibility === "organization"),
      },
      {
        label: "Dari benchmarks",
        items: matching.filter((item) => item.visibility === "global"),
      },
    ].filter((group) => group.items.length > 0);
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

  if (evals.length === 0) {
    return (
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
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-3">
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Filter evals…"
            aria-label="Filter evals"
            className="pl-9"
            disabled={disabled}
          />
        </div>
        <span className="shrink-0 text-xs text-muted-foreground">
          {value.length}/{ROUTER_EVAL_IMPORTS_MAX_COUNT} imported
        </span>
      </div>

      <div className="max-h-72 space-y-4 overflow-y-auto pr-1">
        {groups.length === 0 ? (
          <div className="py-6 text-center text-sm text-muted-foreground">
            No evals match “{query}”.
          </div>
        ) : (
          groups.map((group) => (
            <div key={group.label} className="space-y-2.5">
              <div className="border-b border-border pb-2 text-sm font-medium">
                {group.label}
              </div>
              <div className="grid gap-2 md:grid-cols-2">
                {group.items.map((item) => (
                  <label
                    key={item.id}
                    title={item.description ?? item.name}
                    className="group/eval flex min-w-0 cursor-pointer items-start gap-2 rounded border border-border bg-muted/10 p-2 text-sm"
                  >
                    <Checkbox
                      checked={selected.has(item.id)}
                      onChange={() => toggle(item.id)}
                      disabled={
                        disabled ||
                        (!selected.has(item.id) &&
                          selected.size >= ROUTER_EVAL_IMPORTS_MAX_COUNT)
                      }
                      className="mt-0.5"
                    />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-foreground">
                        {item.name}
                      </span>
                      <span className="mt-1 block truncate text-xs text-muted-foreground">
                        {item.metric_name}
                        {item.metric_unit ? ` (${item.metric_unit})` : ""} ·{" "}
                        {item.row_count} rows
                      </span>
                    </span>
                  </label>
                ))}
              </div>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
