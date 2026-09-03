import type { RouterModelGroup, RouterModelSuggestion } from "./auth";
import {
  addCanonicalModels,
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
  return addCanonicalModels(
    { modelProviders: {}, modelThinkingLevels: {}, fastModels: [] },
    rows,
    Object.keys(suggestion.models),
  );
}
