import type {
  ProviderKeySource,
  ReasoningEffort,
  RouterDefaultReasoningEffort,
  RouterModel,
  RouterModelGroup,
} from "@/lib/auth";

const PROVIDER_LABELS: Record<string, string> = {
  openai: "OpenAI",
  anthropic: "Anthropic",
  fireworks: "Fireworks",
};

export const THINKING_LEVEL_OPTIONS: {
  value: RouterDefaultReasoningEffort;
  label: string;
  description: string;
}[] = [
  {
    value: "off",
    label: "Off",
    description: "Use a non-reasoning mode when the model supports one.",
  },
  { value: "minimal", label: "Minimal", description: "Smallest reasoning budget." },
  { value: "low", label: "Low", description: "Lower reasoning budget." },
  { value: "medium", label: "Medium", description: "Balanced reasoning budget." },
  { value: "high", label: "High", description: "Higher reasoning budget." },
  { value: "xhigh", label: "Extra High", description: "Very high reasoning budget." },
  { value: "max", label: "Max", description: "Maximum reasoning budget." },
];

const THINKING_LEVEL_LABELS: Record<ReasoningEffort, string> = {
  off: "Off",
  minimal: "Minimal",
  low: "Low",
  medium: "Medium",
  high: "High",
  xhigh: "Extra High",
  max: "Max",
};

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

export function modelCostLabel(model: Pick<RouterModel, "cost">): string {
  const cachedInput =
    model.cost.cached_input == null
      ? "Input Rate"
      : `${formatCost(model.cost.cached_input)}/M`;
  return `In ${formatCost(model.cost.input)}/M · Cached ${cachedInput} · Out ${formatCost(model.cost.output)}/M`;
}

export function thinkingLevelLabel(level: RouterDefaultReasoningEffort): string {
  return THINKING_LEVEL_LABELS[level];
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
