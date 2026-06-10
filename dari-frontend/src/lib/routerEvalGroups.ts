import type { EvalSummary } from "./auth";
import { formatEvalSourceKind } from "./evalSourceKind";
import { sortedPublicEvals } from "./evalOrdering";

export type EvalGroupKind = "organization" | "global";

export type EvalGroup = {
  kind: EvalGroupKind;
  label: string;
  items: EvalSummary[];
  totalItems: number;
};

export function buildEvalGroups(evals: EvalSummary[], query: string): EvalGroup[] {
  const q = query.trim().toLowerCase();
  const matching = q ? evals.filter((item) => evalMatchesQuery(item, q)) : evals;
  return [
    {
      kind: "organization",
      label: "Your Evals",
      items: matching.filter((item) => item.visibility === "organization"),
      totalItems: evals.filter((item) => item.visibility === "organization").length,
    },
    {
      kind: "global",
      label: "Public Evals",
      items: sortedPublicEvals(
        matching.filter((item) => item.visibility === "global")
      ),
      totalItems: evals.filter((item) => item.visibility === "global").length,
    },
  ];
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
    formatEvalSourceKind(item.source_kind),
  ].some((term) => term.toLowerCase().includes(query));
}
