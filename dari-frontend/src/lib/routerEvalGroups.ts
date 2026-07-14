import type { EvalSummary } from "./auth";
import { formatEvalSourceKind } from "./evalSourceKind";
import { sortedPublicEvals } from "./evalOrdering";

type EvalGroupKind = "organization" | "global";

export const ROUTER_EVAL_RESULTS_MAX_COUNT = 6;

export type EvalGroup = {
  kind: EvalGroupKind;
  label: string;
  items: EvalSummary[];
  matchingItemCount: number;
  totalItems: number;
};

export function buildEvalGroups(
  evals: EvalSummary[],
  query: string,
): EvalGroup[] {
  const q = query.trim().toLowerCase();
  const matching = q ? evals.filter((item) => evalMatchesQuery(item, q)) : evals;
  const organizationEvals = matching.filter(
    (item) => item.visibility === "organization",
  );
  const globalEvals = sortedPublicEvals(
    matching.filter((item) => item.visibility === "global"),
  );
  return [
    {
      kind: "organization",
      label: "Your Evals",
      items: organizationEvals.slice(0, ROUTER_EVAL_RESULTS_MAX_COUNT),
      matchingItemCount: organizationEvals.length,
      totalItems: evals.filter((item) => item.visibility === "organization")
        .length,
    },
    {
      kind: "global",
      label: "Public Evals",
      items: globalEvals.slice(0, ROUTER_EVAL_RESULTS_MAX_COUNT),
      matchingItemCount: globalEvals.length,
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
