import type {
  ProviderKeySource,
  RouterModel,
  RouterModelGroup,
  RoutingStrategy,
} from "@/lib/auth";
import { THINKING_LEVEL_OPTIONS, type ReasoningEffort } from "../lib/reasoning";

const PROVIDER_LABELS: Record<string, string> = {
  openai: "OpenAI",
  anthropic: "Anthropic",
  fireworks: "Fireworks",
  "amazon-bedrock": "Amazon Bedrock",
  azure: "Microsoft Azure",
};

const ROUTER_STRATEGY_LABELS: Record<RoutingStrategy, string> = {
  slm: "Finetuned SLM",
  custom: "Custom",
};

const PERSONAL_SUBSCRIPTION_MODEL_OWNERS = new Set(["anthropic", "openai"]);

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

export function modelsSupportPersonalSubscriptions(
  models: readonly string[],
): boolean {
  return models.some((model) =>
    PERSONAL_SUBSCRIPTION_MODEL_OWNERS.has(model.split("/", 1)[0]),
  );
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

export function formatCost(value: number): string {
  return `$${value.toLocaleString(undefined, {
    maximumFractionDigits: value < 1 ? 3 : 2,
  })}`;
}
