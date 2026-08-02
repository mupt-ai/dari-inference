import type { EvalSummary } from "./auth";
import { sortedPublicEvals } from "./evalOrdering";
import {
  groupPublicEvalsBySource,
  type EvalSourceGroup,
} from "./evalSourceGroups";

type EvalGroupKind = "organization" | "global";

export type EvalGroup = {
  kind: EvalGroupKind;
  label: string;
  items: EvalSummary[];
  sourceGroups: EvalSourceGroup[];
  totalItems: number;
};

export function buildEvalGroups(
  evals: EvalSummary[],
  query: string,
): EvalGroup[] {
  const q = query.trim().toLowerCase();
  const matching = q ? evals.filter((item) => evalMatchesQuery(item, q)) : evals;
  const organizationEvals = matching.filter(
    (item) => item.organization_id !== null,
  );
  const matchingGlobalEvals = matching.filter(
    (item) => item.organization_id === null,
  );
  const globalEvals = sortedPublicEvals(matchingGlobalEvals);
  return [
    {
      kind: "organization",
      label: "Your Evals",
      items: organizationEvals,
      sourceGroups: [],
      totalItems: evals.filter((item) => item.organization_id !== null).length,
    },
    {
      kind: "global",
      label: "Public Evals",
      items: globalEvals,
      sourceGroups: groupPublicEvalsBySource(matchingGlobalEvals),
      totalItems: evals.filter((item) => item.organization_id === null).length,
    },
  ];
}

function evalMatchesQuery(item: EvalSummary, query: string): boolean {
  return [
    item.id,
    item.name,
    item.description ?? "",
    item.source_name ?? "",
    String(item.min_score),
    String(item.max_score),
  ].some((term) => term.toLowerCase().includes(query));
}
