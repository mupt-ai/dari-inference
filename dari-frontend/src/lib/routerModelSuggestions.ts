import type { RouterModelGroup, RouterModelSuggestion } from "./auth";
import {
  selectModelProvider,
  canonicalModelRows,
  selectableCanonicalModelRows,
  type ProviderSelectionState,
} from "./routerModelProviderSelection";

export type RouterModelSuggestionId = string;

export function applyModelSuggestion(
  suggestion: RouterModelSuggestion,
  groups: RouterModelGroup[],
): ProviderSelectionState {
  const rows = selectableCanonicalModelRows(canonicalModelRows(groups));
  const rowsById = new Map(rows.map((row) => [row.id, row]));
  let result: ProviderSelectionState = {
    modelProviders: {},
    modelThinkingLevels: {},
    fastModels: [],
  };
  for (const modelId of suggestion.model_ids) {
    const row = rowsById.get(modelId);
    const levels = suggestion.models[modelId];
    if (!row) continue;
    const offering = row.offerings[0];
    if (!levels || !offering) continue;
    result = selectModelProvider(
      {
        ...result,
        modelThinkingLevels: {
          ...result.modelThinkingLevels,
          [row.id]: levels,
        },
      },
      row,
      offering.model.provider,
    );
  }
  return result;
}
