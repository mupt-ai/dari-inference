import type { RouterModel, RouterModelGroup } from "@/lib/auth";

const PROVIDER_LABELS: Record<string, string> = {
  openai: "OpenAI",
  anthropic: "Anthropic",
  openrouter: "OpenRouter",
};

export function providersForModels(
  models: readonly string[],
  groups: readonly RouterModelGroup[] | null
): string[] {
  return [...new Set(models.map((model) => providerForModel(model, groups)))];
}

function providerForModel(
  model: string,
  groups: readonly RouterModelGroup[] | null
): string {
  const catalogProvider = providerFromCatalog(model, groups);
  if (catalogProvider) return catalogProvider;
  if (model.startsWith("openai/")) return "openai";
  if (model.startsWith("anthropic/")) return "anthropic";
  return "openrouter";
}

function providerFromCatalog(
  modelId: string,
  groups: readonly RouterModelGroup[] | null
): string | null {
  for (const group of groups ?? []) {
    if (group.models.some((model) => model.id === modelId)) return group.provider;
  }
  return null;
}

export function providerLabel(provider: string): string {
  return PROVIDER_LABELS[provider] ?? provider;
}

export function formatProviderNames(providers: string[]): string {
  return providers.map(providerLabel).join(", ");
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
