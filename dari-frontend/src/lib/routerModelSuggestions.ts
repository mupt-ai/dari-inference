import type { RouterModelGroup } from "./auth";
import {
  addCanonicalModels,
  canonicalModelRows,
  selectableCanonicalModelRows,
  type ProviderSelectionState,
} from "./routerModelProviderSelection";

export type RouterModelSuggestionId = "claude-code" | "codex" | "general";

export type RouterModelSuggestion = {
  id: RouterModelSuggestionId;
  label: string;
  description: string;
  modelIds: readonly string[];
};

export const ROUTER_MODEL_SUGGESTIONS: readonly RouterModelSuggestion[] = [
  {
    id: "general",
    label: "General",
    description: "The models behind the default Dari Recommended Router.",
    modelIds: [
      "openai/gpt-5.6-sol",
      "zai-org/GLM-5.3",
      "zai-org/GLM-5.3-Flash",
    ],
  },
  {
    id: "codex",
    label: "Codex",
    description: "GPT-5.6 Sol, Terra, and Luna.",
    modelIds: [
      "openai/gpt-5.6-sol",
      "openai/gpt-5.6-terra",
      "openai/gpt-5.6-luna",
    ],
  },
  {
    id: "claude-code",
    label: "Claude Code",
    description: "Claude Fable 5.1, Opus 5, and GLM 5.3 Flash.",
    modelIds: [
      "anthropic/claude-fable-5-1",
      "anthropic/claude-opus-5",
      "zai-org/GLM-5.3-Flash",
    ],
  },
];

export function applyModelSuggestion(
  suggestion: RouterModelSuggestion,
  groups: RouterModelGroup[],
): ProviderSelectionState {
  const rows = selectableCanonicalModelRows(canonicalModelRows(groups));
  return addCanonicalModels(
    { modelProviders: {}, modelThinkingLevels: {}, fastModels: [] },
    rows,
    suggestion.modelIds,
  );
}
