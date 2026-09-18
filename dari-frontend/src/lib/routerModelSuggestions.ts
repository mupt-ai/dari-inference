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
  let result: ProviderSelectionState = { modelProviders: {}, modelThinkingLevels: {}, fastModels: [] };
  for (const row of rows) {
    const levels = suggestion.models[row.id];
    const offering = row.offerings[0];
    if (!levels || !offering) continue;
    result = selectModelProvider(
      { ...result, modelThinkingLevels: { ...result.modelThinkingLevels, [row.id]: levels } },
      row,
      offering.model.provider,
    );
  }
  return result;
}
