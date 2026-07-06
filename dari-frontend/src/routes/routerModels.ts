import type {
  ProviderKeySource,
  RouterModel,
  RouterModelGroup,
} from "@/lib/auth";

const PROVIDER_LABELS: Record<string, string> = {
  openai: "OpenAI",
  anthropic: "Anthropic",
  fireworks: "Fireworks",
};

export function providersForModels(
  models: readonly string[],
  groups?: RouterModelGroup[] | null,
): string[] {
  const lookup = modelProviderLookup(groups);
  return [...new Set(models.map((model) => providerForModel(model, lookup)))];
}

export function providerForModel(
  model: string,
  lookup?: Map<string, string>,
): string {
  const fromCatalog = lookup?.get(model);
  if (fromCatalog) return fromCatalog;
  const slash = model.indexOf("/");
  return slash === -1 ? model : model.slice(0, slash);
}

function modelProviderLookup(
  groups?: RouterModelGroup[] | null,
): Map<string, string> | undefined {
  if (!groups) return undefined;
  const lookup = new Map<string, string>();
  for (const group of groups) {
    for (const model of group.models) {
      lookup.set(model.id, model.provider);
    }
  }
  return lookup;
}

export function providerLabel(
  provider: string,
  groups?: RouterModelGroup[] | null,
): string {
  const fromCatalog = groups?.find(
    (group) => group.provider === provider,
  )?.provider_label;
  return fromCatalog ?? PROVIDER_LABELS[provider] ?? provider;
}

// Managed (Dari-held) keys only exist for catalog models that explicitly
// support them. Unknown models land on "Use My Key" instead of "Managed".
export function providerSupportsManagedKey(
  provider: string,
  groups?: RouterModelGroup[] | null,
  selectedModels?: readonly string[],
): boolean {
  const group = groups?.find((item) => item.provider === provider);
  if (!group) return false;
  const selected = selectedModels ? new Set(selectedModels) : null;
  const models = selected
    ? group.models.filter((model) => selected.has(model.id))
    : group.models;
  return models.length > 0 && models.every((model) => model.supports_managed_key);
}

export function defaultProviderKeySource(
  provider: string,
  groups?: RouterModelGroup[] | null,
  selectedModels?: readonly string[],
): ProviderKeySource {
  return providerSupportsManagedKey(provider, groups, selectedModels)
    ? "managed"
    : "user";
}

export function formatProviderNames(providers: string[]): string {
  return providers.map((provider) => providerLabel(provider)).join(", ");
}

export function shortModelName(model: string): string {
  const slash = model.indexOf("/");
  return slash === -1 ? model : model.slice(slash + 1);
}

export function modelDisplayName(model: RouterModel): string {
  return model.display_name || shortModelName(model.id);
}

export function modelCostLabel(model: Pick<RouterModel, "cost">): string {
  return `In ${formatCost(model.cost.input)}/M · Out ${formatCost(model.cost.output)}/M`;
}

function formatCost(value: number): string {
  return `$${value.toLocaleString(undefined, {
    maximumFractionDigits: value < 1 ? 3 : 2,
  })}`;
}
