import type {
  RoutingActivityModel,
  RoutingActivityModelTransition,
} from "@/lib/routingActivity";
import { compareThinkingLevels } from "../../lib/reasoning";
import type {
  TableSort,
  TableSortDirection,
} from "@/components/SortableTableHeader";

export type ModelSortColumn =
  | "model"
  | "steps"
  | "tokens"
  | "spend"
  | "costPerStep"
  | "savings"
  | "latency"
  | "nonCompletion";
export type TransitionSortColumn = "occurrences" | "conversations";

export const MODEL_SORT_DEFAULTS: Record<ModelSortColumn, TableSortDirection> =
  {
    model: "asc",
    steps: "desc",
    tokens: "desc",
    spend: "desc",
    costPerStep: "desc",
    savings: "desc",
    latency: "desc",
    nonCompletion: "desc",
  };

export const TRANSITION_SORT_DEFAULTS: Record<
  TransitionSortColumn,
  TableSortDirection
> = {
  occurrences: "desc",
  conversations: "desc",
};

const LABEL_COLLATOR = new Intl.Collator("en", {
  sensitivity: "base",
  numeric: true,
});

export function nextTableSort<Column extends string>(
  current: TableSort<Column>,
  column: Column,
  defaults: Record<Column, TableSortDirection>,
): TableSort<Column> {
  if (current.column !== column) {
    return { column, direction: defaults[column] };
  }
  return {
    column,
    direction: current.direction === "asc" ? "desc" : "asc",
  };
}

export function sortModels(
  models: RoutingActivityModel[],
  sort: TableSort<ModelSortColumn>,
): RoutingActivityModel[] {
  return [...models].sort((left, right) => {
    if (sort.column === "model") {
      return applyDirection(compareModelRoutes(left, right), sort.direction);
    }
    const compared = compareNullableNumber(
      modelSortValue(left, sort.column),
      modelSortValue(right, sort.column),
      sort.direction,
    );
    if (compared !== 0) return compared;
    return compareModelRoutes(left, right);
  });
}

function compareModelRoutes(
  left: RoutingActivityModel,
  right: RoutingActivityModel,
): number {
  return (
    LABEL_COLLATOR.compare(left.model, right.model) ||
    compareThinkingLevels(left.thinking_level, right.thinking_level)
  );
}

export function sortTransitions(
  transitions: RoutingActivityModelTransition[],
  sort: TableSort<TransitionSortColumn>,
): RoutingActivityModelTransition[] {
  return [...transitions].sort((left, right) => {
    const compared = compareNumber(
      transitionSortValue(left, sort.column),
      transitionSortValue(right, sort.column),
    );
    return (
      applyDirection(compared, sort.direction) ||
      compareNumber(right.occurrences, left.occurrences) ||
      LABEL_COLLATOR.compare(transitionLabel(left), transitionLabel(right))
    );
  });
}

function modelSortValue(
  model: RoutingActivityModel,
  column: Exclude<ModelSortColumn, "model">,
): number | null {
  if (column === "steps") return model.model_steps;
  if (column === "tokens") return model.provider_total_tokens;
  if (column === "spend") {
    return model.provider_spend_usd === null
      ? null
      : Number(model.provider_spend_usd);
  }
  if (column === "costPerStep") {
    return model.provider_cost_per_step_usd === null
      ? null
      : Number(model.provider_cost_per_step_usd);
  }
  if (column === "savings") {
    return model.savings_vs_most_expensive_usd === null
      ? null
      : Number(model.savings_vs_most_expensive_usd);
  }
  if (column === "latency") return model.provider_latency_p95_ms;
  return model.non_completion_rate;
}

function transitionSortValue(
  transition: RoutingActivityModelTransition,
  column: TransitionSortColumn,
): number {
  if (column === "occurrences") return transition.occurrences;
  return transition.conversations;
}

function compareNumber(left: number, right: number): number {
  return left === right ? 0 : left < right ? -1 : 1;
}

function compareNullableNumber(
  left: number | null,
  right: number | null,
  direction: TableSortDirection,
): number {
  if (left === null && right === null) return 0;
  if (left === null) return 1;
  if (right === null) return -1;
  return applyDirection(compareNumber(left, right), direction);
}

function applyDirection(
  compared: number,
  direction: TableSortDirection,
): number {
  return direction === "asc" ? compared : -compared;
}

function transitionLabel(transition: RoutingActivityModelTransition): string {
  return `${transition.from_provider}/${transition.from_model}/${transition.from_thinking_level}/${transition.to_provider}/${transition.to_model}/${transition.to_thinking_level}`;
}
