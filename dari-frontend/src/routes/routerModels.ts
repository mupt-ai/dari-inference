import type { RouterModel } from "@/lib/auth";

const PROVIDER_LABELS: Record<string, string> = {
  openai: "OpenAI",
  anthropic: "Anthropic",
  openrouter: "OpenRouter",
};

export function providersForModels(models: readonly string[]): string[] {
  return [...new Set(models.map(providerForModel))];
}

function providerForModel(model: string): string {
  if (model.startsWith("openai/")) return "openai";
  if (model.startsWith("anthropic/")) return "anthropic";
  return "openrouter";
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
