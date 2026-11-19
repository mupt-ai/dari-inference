import type { RouterModel, RouterModelGroup } from "./auth";
import { THINKING_LEVEL_OPTIONS, type ReasoningEffort } from "./reasoning";

export type CanonicalModelOffering = {
  model: RouterModel;
  providerLabel: string;
};

export type CanonicalModelRow = {
  id: string;
  displayName: string;
  deprecated: boolean;
  offerings: CanonicalModelOffering[];
};

export type ProviderSelectionState = {
  modelProviders: Record<string, string>;
  modelThinkingLevels: Record<string, ReasoningEffort[]>;
  fastModels: string[];
};

export type AddModelsResult = ProviderSelectionState & {
  added: number;
};

export function canonicalModelRows(groups: RouterModelGroup[]): CanonicalModelRow[] {
  const rows = new Map<string, CanonicalModelRow>();
  for (const group of groups) {
    for (const model of group.models) {
      const row = rows.get(model.id) ?? {
        id: model.id,
        displayName: model.display_name,
        deprecated: model.deprecated === true,
        offerings: [],
      };
      row.deprecated = row.deprecated || model.deprecated === true;
      row.offerings.push({ model, providerLabel: group.provider_label });
      rows.set(model.id, row);
    }
  }
  for (const row of rows.values()) {
    row.offerings.sort((left, right) => {
      const defaultProvider =
        left.model.default_provider ?? right.model.default_provider;
      if (defaultProvider) {
        if (left.model.provider === defaultProvider) return -1;
        if (right.model.provider === defaultProvider) return 1;
      }
      return left.providerLabel.localeCompare(right.providerLabel);
    });
  }
  return [...rows.values()].sort((left, right) =>
    left.displayName.localeCompare(right.displayName),
  );
}

export function selectableCanonicalModelRows(
  rows: readonly CanonicalModelRow[],
): CanonicalModelRow[] {
  return rows.filter((row) => !row.deprecated);
}

export function selectedOffering(
  row: CanonicalModelRow,
  provider: string | undefined,
): CanonicalModelOffering | undefined {
  if (provider) {
    return row.offerings.find((offering) => offering.model.provider === provider);
  }
  return row.offerings[0];
}

function levelsForOffering(
  offering: CanonicalModelOffering,
  current: ReasoningEffort[] | undefined,
): ReasoningEffort[] {
  const supported = offering.model.supported_thinking_levels;
  if (supported == null) {
    return current?.length
      ? current
      : THINKING_LEVEL_OPTIONS.map((level) => level.value);
  }
  const retained = (current ?? []).filter((level) => supported.includes(level));
  if (retained.length) return retained;
  const preferred = offering.model.default_thinking_level;
  if (preferred && supported.includes(preferred)) return [preferred];
  return supported.length ? [supported[0]] : [];
}

export function selectModelProvider(
  state: ProviderSelectionState,
  row: CanonicalModelRow,
  provider: string,
): ProviderSelectionState {
  const offering = row.offerings.find((item) => item.model.provider === provider);
  if (!offering) return state;
  const levels = levelsForOffering(
    offering,
    state.modelThinkingLevels[row.id],
  );
  const modelThinkingLevels = { ...state.modelThinkingLevels };
  if (levels.length) modelThinkingLevels[row.id] = levels;
  else delete modelThinkingLevels[row.id];
  return {
    modelProviders: { ...state.modelProviders, [row.id]: provider },
    modelThinkingLevels,
    fastModels: offering.model.supports_fast_mode
      ? state.fastModels
      : state.fastModels.filter((modelId) => modelId !== row.id),
  };
}

export function addCanonicalModels(
  state: ProviderSelectionState,
  rows: CanonicalModelRow[],
  modelIds: Iterable<string>,
): AddModelsResult {
  let next = state;
  let added = 0;
  const selected = new Set(Object.keys(state.modelThinkingLevels));
  const requested = new Set(modelIds);
  for (const row of rows) {
    if (!requested.has(row.id) || selected.has(row.id)) continue;
    const nativeOffering = row.offerings[0];
    if (!nativeOffering) continue;
    next = selectModelProvider(next, row, nativeOffering.model.provider);
    added += 1;
  }
  return { ...next, added };
}

export function deselectCanonicalModel(
  state: ProviderSelectionState,
  modelId: string,
): ProviderSelectionState {
  const modelProviders = { ...state.modelProviders };
  const modelThinkingLevels = { ...state.modelThinkingLevels };
  delete modelProviders[modelId];
  delete modelThinkingLevels[modelId];
  return {
    modelProviders,
    modelThinkingLevels,
    fastModels: state.fastModels.filter((candidate) => candidate !== modelId),
  };
}

export function modelFamilyLabel(modelId: string): string {
  const family = modelId.split("/", 1)[0];
  return ({ openai: "OpenAI", anthropic: "Anthropic", google: "Google", xai: "xAI", meta: "Meta", fireworks: "Fireworks" } as Record<string, string>)[family] ?? family;
}
