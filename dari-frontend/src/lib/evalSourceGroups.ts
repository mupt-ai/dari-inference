import type { EvalSummary } from "./auth";
import { sortedPublicEvals } from "./evalOrdering";

export type EvalSourceGroup = {
  key: string;
  /** Attributed source name, or null for the unattributed bucket. */
  name: string | null;
  label: string;
  /** Origin shared by every source_url in the group, when unambiguous. */
  homepageUrl: string | null;
  homepageHost: string | null;
  items: EvalSummary[];
};

const UNATTRIBUTED_KEY = "__unattributed__";
const UNATTRIBUTED_LABEL = "Other Public Evals";
// Benchmarks built from real repositories' pull requests lead the page.
const FEATURED_SOURCE = "SelfBench";

/** Case-insensitive match on an eval's name, description, or source. */
export function evalMatchesSearch(item: EvalSummary, query: string): boolean {
  const needle = query.trim().toLowerCase();
  if (!needle) return true;
  return [item.name, item.description, item.source_name].some((value) =>
    value?.toLowerCase().includes(needle),
  );
}

export function groupPublicEvalsBySource(
  publicEvals: EvalSummary[]
): EvalSourceGroup[] {
  const grouped = new Map<string, EvalSummary[]>();
  for (const item of sortedPublicEvals(publicEvals)) {
    const key = item.source_name?.trim() || UNATTRIBUTED_KEY;
    const bucket = grouped.get(key);
    if (bucket) {
      bucket.push(item);
    } else {
      grouped.set(key, [item]);
    }
  }
  return [...grouped.entries()]
    .map(([key, items]) => buildGroup(key, items))
    .sort(compareGroups);
}

export function sourceHost(url: string): string | null {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return null;
  }
}

function buildGroup(key: string, items: EvalSummary[]): EvalSourceGroup {
  const name = key === UNATTRIBUTED_KEY ? null : key;
  const homepageUrl = name === null ? null : sharedSourceOrigin(items);
  return {
    key,
    name,
    label: name ?? UNATTRIBUTED_LABEL,
    homepageUrl,
    homepageHost: homepageUrl === null ? null : sourceHost(homepageUrl),
    items,
  };
}

function compareGroups(left: EvalSourceGroup, right: EvalSourceGroup): number {
  if ((left.name === FEATURED_SOURCE) !== (right.name === FEATURED_SOURCE)) {
    return left.name === FEATURED_SOURCE ? -1 : 1;
  }
  if ((left.name === null) !== (right.name === null)) {
    return left.name === null ? 1 : -1;
  }
  return left.label.localeCompare(right.label);
}

function sharedSourceOrigin(items: EvalSummary[]): string | null {
  let origin: string | null = null;
  for (const item of items) {
    if (!item.source_url) continue;
    let parsed: URL;
    try {
      parsed = new URL(item.source_url);
    } catch {
      return null;
    }
    if (origin === null) {
      origin = parsed.origin;
    } else if (origin !== parsed.origin) {
      return null;
    }
  }
  return origin;
}
