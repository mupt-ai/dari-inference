import { paretoFrontier } from "@mupt-ai/dari-pareto";

import type { EvalPick, EvalScore } from "./auth";
import { REASONING_EFFORTS, type ReasoningEffort } from "./reasoning";

/** One scored model setting, as the results chart and table show it. */
export type EvalResultRow = {
  id: string;
  modelId: string;
  label: string;
  thinkingLevel: ReasoningEffort | null;
  score: number;
  cost: number | null;
  costEstimated: boolean;
  notes: string | null;
  vendor: Vendor;
  onFrontier: boolean;
};

export type Vendor = { name: string; color: string };

/**
 * Model vendors by the namespace their model IDs start with. A vendor keeps one color on every
 * chart; an unlisted vendor keeps its namespace as its name and the muted color.
 */
const VENDORS: Record<string, Vendor> = {
  openai: { name: "OpenAI", color: "var(--chart-green)" },
  anthropic: { name: "Anthropic", color: "var(--chart-orange)" },
  google: { name: "Google", color: "var(--chart-blue)" },
  "zai-org": { name: "Z.ai", color: "var(--chart-violet)" },
  "deepseek-ai": { name: "DeepSeek", color: "var(--chart-indigo)" },
  moonshotai: { name: "Moonshot AI", color: "var(--chart-rose)" },
  xai: { name: "xAI", color: "var(--chart-cyan)" },
  qwen: { name: "Qwen", color: "var(--chart-lime)" },
};

const OTHER_VENDOR_COLOR = "hsl(var(--muted-foreground))";

export function modelVendor(modelId: string): Vendor {
  const namespace = modelId.includes("/") ? modelId.split("/")[0] : "";
  return (
    VENDORS[namespace.toLowerCase()] ?? {
      name: namespace || "Other",
      color: OTHER_VENDOR_COLOR,
    }
  );
}

export function scoreCost(metadata: Record<string, unknown>): number | null {
  const value = metadata.cost_per_task_usd;
  return typeof value === "number" && Number.isFinite(value) && value >= 0
    ? value
    : null;
}

/**
 * Rows for every score, best first. A row is on the frontier when no other priced row scores
 * at least as well for no more cost, and strictly better on one; unpriced rows never are.
 */
export function evalResultRows(
  scores: EvalScore[],
  modelLabel: (modelId: string) => string,
): EvalResultRow[] {
  const rows = scores.map((score): EvalResultRow => ({
    id: score.id,
    modelId: score.model_id,
    label: modelLabel(score.model_id),
    thinkingLevel: score.thinking_level ?? null,
    score: score.score,
    cost: scoreCost(score.metadata_json),
    costEstimated: score.metadata_json.cost_per_task_estimated === true,
    notes: score.notes,
    vendor: modelVendor(score.model_id),
    onFrontier: false,
  }));
  const frontier = new Set(
    paretoFrontier(
      rows.flatMap((row) =>
        row.cost === null ? [] : [{ id: row.id, label: row.label, x: row.cost, y: row.score }],
      ),
      { xObjective: "minimize", yObjective: "maximize" },
    ).map((point) => point.id),
  );
  return rows
    .map((row) => ({ ...row, onFrontier: frontier.has(row.id) }))
    .sort(
      (left, right) =>
        right.score - left.score ||
        (left.cost ?? Infinity) - (right.cost ?? Infinity),
    );
}

export function pickLabel(pick: EvalPick): string {
  if (pick.roles.length > 1) return "Best & Cheapest";
  return pick.roles[0] === "lowest_cost" ? "Cheapest" : "Best Score";
}

/** A cost per task: three decimals under ten cents, two above. */
export function formatCost(value: number): string {
  if (value === 0) return "$0";
  return `$${value.toFixed(value < 0.1 ? 3 : 2)}`;
}

/** A score with at most one decimal, for dense tables and cards. */
export function formatResultScore(value: number): string {
  return Number.isInteger(value) ? String(value) : value.toFixed(1);
}

export type EvalResultSortColumn = "thinking" | "score" | "cost";

export type EvalResultSort = {
  column: EvalResultSortColumn;
  direction: "asc" | "desc";
};

/** Rows in the given order; unpriced rows and rows without a level sort last either way. */
export function sortEvalResultRows(
  rows: EvalResultRow[],
  sort: EvalResultSort,
): EvalResultRow[] {
  const sign = sort.direction === "asc" ? 1 : -1;
  return [...rows].sort((left, right) => {
    const a = sortValue(left, sort.column);
    const b = sortValue(right, sort.column);
    if (a === null || b === null) return a === b ? 0 : a === null ? 1 : -1;
    return (a - b) * sign;
  });
}

function sortValue(row: EvalResultRow, column: EvalResultSortColumn): number | null {
  if (column === "score") return row.score;
  if (column === "cost") return row.cost;
  return row.thinkingLevel === null ? null : REASONING_EFFORTS.indexOf(row.thinkingLevel);
}
