import type {
  ProviderKeySource,
  RouterModel,
  RouterModelGroup,
  RoutingStrategy,
} from "@/lib/auth";
import {
  THINKING_LEVEL_OPTIONS,
  thinkingLevelLabel,
  type ReasoningEffort,
} from "../lib/reasoning";

const PROVIDER_LABELS: Record<string, string> = {
  openai: "OpenAI",
  anthropic: "Anthropic",
  fireworks: "Fireworks",
};

const ROUTER_STRATEGY_LABELS: Record<RoutingStrategy, string> = {
  slm: "Finetuned SLM",
  custom: "Custom",
};

const DEFAULT_ROUTER_CONTEXT_WINDOW = 128_000;

export function providersForModels(
  models: readonly string[],
  groups?: RouterModelGroup[] | null,
): string[] {
  const lookup = modelProviderLookup(groups);
  return [...new Set(models.map((model) => providerForModel(model, lookup)))];
}

function providerForModel(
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

export function routerStrategyLabel(strategy: RoutingStrategy): string {
  return ROUTER_STRATEGY_LABELS[strategy];
}

export function providerSupportsManagedKey(
  provider: string,
  groups?: RouterModelGroup[] | null,
  selectedModels?: readonly string[],
): boolean {
  const models = providerModels(provider, groups, selectedModels);
  return models.length > 0 && models.every((model) => model.supports_managed_key);
}

export function providerCredentialId(
  provider: string,
  groups?: RouterModelGroup[] | null,
  selectedModels?: readonly string[],
): string | null {
  const credentialIds = [
    ...new Set(
      providerModels(provider, groups, selectedModels)
        .map((model) => model.credential_id)
        .filter((value): value is string => Boolean(value)),
    ),
  ];
  return credentialIds.length === 1 ? credentialIds[0] : null;
}

export function providerRequiresRouterKey(
  provider: string,
  groups?: RouterModelGroup[] | null,
  selectedModels?: readonly string[],
): boolean {
  return providerCredentialId(provider, groups, selectedModels) === null;
}

function providerModels(
  provider: string,
  groups?: RouterModelGroup[] | null,
  selectedModels?: readonly string[],
): RouterModel[] {
  const group = groups?.find((item) => item.provider === provider);
  if (!group) return [];
  const selected = selectedModels ? new Set(selectedModels) : null;
  return selected
    ? group.models.filter((model) => selected.has(model.id))
    : group.models;
}

// Resolves the effective key source for a provider from the user's selection
// and managed-key availability (null while the catalog is still loading, which
// keeps a stored "managed" selection until availability is known).
export function resolveProviderKeySource(
  selected: ProviderKeySource | undefined,
  managedSupported: boolean | null,
): ProviderKeySource {
  if (selected === "managed" && managedSupported === false) return "user";
  return selected ?? (managedSupported ? "managed" : "user");
}

export function shortModelName(model: string): string {
  const slash = model.indexOf("/");
  return slash === -1 ? model : model.slice(slash + 1);
}

export function modelDisplayName(model: RouterModel): string {
  return model.display_name || shortModelName(model.id);
}

export function catalogModelById(
  groups: RouterModelGroup[] | null | undefined,
  modelId: string,
): RouterModel | null {
  for (const group of groups ?? []) {
    for (const model of group.models) {
      if (model.id === modelId) return model;
    }
  }
  return null;
}

export function modelCostLabel(model: Pick<RouterModel, "cost">): string {
  const cachedInput =
    model.cost.cached_input == null
      ? "Input Rate"
      : `${formatCost(model.cost.cached_input)}/M`;
  return `In ${formatCost(model.cost.input)}/M · Cached ${cachedInput} · Out ${formatCost(model.cost.output)}/M`;
}

export function effectiveRouterContextWindow(
  models: readonly string[],
  groups?: RouterModelGroup[] | null,
): number | null {
  if (models.length === 0) return null;
  const catalog = new Map(
    (groups ?? []).flatMap((group) =>
      group.models.map((model) => [model.id, model] as const),
    ),
  );
  const routableModels = models.flatMap((modelId) => {
    const model = catalog.get(modelId);
    return model ? [model] : [];
  });
  if (routableModels.length === 0) return DEFAULT_ROUTER_CONTEXT_WINDOW;
  return Math.min(
    ...routableModels.map((model) => {
      const contextWindow =
        model.context_window ?? DEFAULT_ROUTER_CONTEXT_WINDOW;
      return Number.isFinite(contextWindow) && contextWindow > 0
        ? Math.floor(contextWindow)
        : DEFAULT_ROUTER_CONTEXT_WINDOW;
    }),
  );
}

export function formatContextWindow(contextWindow: number): string {
  const tokens = new Intl.NumberFormat("en", {
    notation: "compact",
    maximumFractionDigits: 2,
  }).format(contextWindow);
  return `${tokens} Tokens`;
}

export function supportedThinkingLevelsForModel(
  model: Pick<RouterModel, "supported_thinking_levels"> | null | undefined,
): ReasoningEffort[] {
  const supported = new Set(model?.supported_thinking_levels ?? []);
  return THINKING_LEVEL_OPTIONS.map((option) => option.value).filter((level) =>
    supported.has(level),
  );
}

export function thinkingLevelForModel(
  model: Pick<RouterModel, "supported_thinking_levels"> | null | undefined,
  requested: ReasoningEffort | null | undefined,
): ReasoningEffort | null {
  const supported = supportedThinkingLevelsForModel(model);
  if (requested && supported.includes(requested)) return requested;
  if (supported.includes("medium")) return "medium";
  return supported[0] ?? null;
}

export function modelThinkingLevelsLabel(
  model: Pick<RouterModel, "supported_thinking_levels">,
): string {
  const levels = model.supported_thinking_levels;
  if (!levels || levels.length === 0) return "Thinking Not Configured";
  return `Thinking ${levels.map(thinkingLevelLabel).join("/")}`;
}

export function formatCost(value: number): string {
  return `$${value.toLocaleString(undefined, {
    maximumFractionDigits: value < 1 ? 3 : 2,
  })}`;
}
