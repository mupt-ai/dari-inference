import type {
  RoutingActivityModel,
  RoutingActivityModelTransition,
} from "@/lib/routingActivity";
import type {
  TableSort,
  TableSortDirection,
} from "@/routes/observability/SortableTableHeader";

export type ModelSortColumn =
  | "model"
  | "steps"
  | "tokens"
  | "spend"
  | "costPerStep"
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
    let compared: number;
    if (sort.column === "model") {
      compared = LABEL_COLLATOR.compare(left.model, right.model);
    } else if (sort.column === "latency") {
      compared = compareNullableNumber(
        left.provider_latency_p95_ms,
        right.provider_latency_p95_ms,
        sort.direction,
      );
      if (compared !== 0) return compared;
      return LABEL_COLLATOR.compare(left.model, right.model);
    } else {
      compared = compareNumber(
        modelSortValue(left, sort.column),
        modelSortValue(right, sort.column),
      );
    }
    return (
      applyDirection(compared, sort.direction) ||
      LABEL_COLLATOR.compare(left.model, right.model)
    );
  });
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
  column: Exclude<ModelSortColumn, "model" | "latency">,
): number {
  const spend = Number(model.provider_spend_usd ?? 0);
  if (column === "steps") return model.model_steps;
  if (column === "tokens") return model.provider_total_tokens;
  if (column === "spend") return spend;
  if (column === "costPerStep") {
    return model.model_steps ? spend / model.model_steps : 0;
  }
  return model.model_steps ? model.non_completed_steps / model.model_steps : 0;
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
  return `${transition.from_provider}/${transition.from_model}/${transition.to_provider}/${transition.to_model}`;
}
