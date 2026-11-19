import providerModelMappings from "../../../../dari-backend/config/provider-model-mappings.json";
import routerModelCatalog from "../../../../dari-backend/config/router-model-catalog.json";

import type { CachePolicy, ModelPreset, ModelPricing, Provider, ThinkingLevel } from "./types";

type CatalogCost = {
  input: number;
  output: number;
  cached_input: number;
  cache_write: number;
};

type CatalogModel = {
  id: string;
  display_name: string;
  default_provider: string;
  deprecated?: boolean;
  average_output_tokens: Record<string, number | undefined>;
};

type CatalogProviderMapping = {
  model_id: string;
  provider: string;
  context_window: number;
  supported_thinking_levels: string[];
  default_thinking_level: string;
  supports_fast_mode?: boolean;
  cost: CatalogCost;
  fast_mode_cost?: CatalogCost;
};

type Catalog = {
  models: CatalogModel[];
};

type ProviderModelMappings = {
  provider_model_mappings: CatalogProviderMapping[];
};

const DEFAULT_CACHE_HIT_PROBABILITY: Record<Provider, number> = {
  openai: 0.95,
  anthropic: 0.99,
  fireworks: 0.88,
  // 48/50 follow-up requests hit in the July 2026 25-agent Pi benchmark.
  meta: 0.96
};

const DEFAULT_MODEL_BY_PROVIDER: Record<Provider, string> = {
  openai: "openai/gpt-6.2-sol",
  anthropic: "anthropic/claude-fable-5-2",
  fireworks: "deepseek-ai/DeepSeek-V4.1-Flash-1017",
  meta: "meta/muse-spark-1.3"
};

const PROVIDER_LABELS: Record<Provider, string> = {
  openai: "OpenAI",
  anthropic: "Anthropic",
  fireworks: "Fireworks",
  meta: "Meta"
};

const CACHE_POLICY_BY_PROVIDER: Record<Provider, CachePolicy> = {
  openai: "openai-auto",
  anthropic: "anthropic-5m",
  fireworks: "fireworks-auto",
  meta: "meta-unknown"
};

// Anthropic's documented minimum cacheable prompt lengths; unlisted models fall back to 1,024.
const ANTHROPIC_CACHE_MINIMUMS: Record<string, number> = {
  "anthropic/claude-fable-5-2": 512,
  "anthropic/claude-fable-5-1": 512,
  "anthropic/claude-fable-5": 512,
  "anthropic/claude-opus-5-5": 512,
  "anthropic/claude-opus-5": 512,
  "anthropic/claude-sonnet-5-5": 512,
  "anthropic/claude-sonnet-5": 1024,
  "anthropic/claude-haiku-5-5": 512,
  "anthropic/claude-haiku-4-5": 4096
};

// Preserve model IDs published by the embed before the router catalog adopted current canonical IDs.
const LEGACY_MODEL_IDS: Record<string, string> = {
  "fireworks/glm-5p2": "zai-org/GLM-5.2",
  "fireworks/deepseek-v4-pro": "deepseek-ai/DeepSeek-V4-Pro-0813",
  "fireworks/deepseek-ai/DeepSeek-V4-Pro": "deepseek-ai/DeepSeek-V4-Pro-0813",
  "fireworks/deepseek-v4-flash": "deepseek-ai/DeepSeek-V4-Flash-0731",
  "meta/muse-spark-1.1": "meta/muse-spark-1.2"
};

// Model label without its leading provider name (e.g. "OpenAI GPT-5.6 Sol" → "GPT-5.6 Sol").
export function shortModelLabel(model: ModelPreset): string {
  const prefix = `${PROVIDER_LABELS[model.provider]} `;
  return model.label.startsWith(prefix) ? model.label.slice(prefix.length) : model.label;
}

const catalog: Catalog = routerModelCatalog;
const mappings: ProviderModelMappings = providerModelMappings;
const CATALOG_PRESETS = catalog.models.flatMap((model) => {
  const provider = supportedCatalogProvider(model.default_provider, model.id);
  if (!provider) return [];
  const defaultMappings = mappings.provider_model_mappings.filter(
    (mapping) => mapping.model_id === model.id && mapping.provider === model.default_provider
  );
  if (defaultMappings.length !== 1) {
    throw new Error(
      `Catalog model ${model.id} must have exactly one mapping for default provider ${model.default_provider}; found ${defaultMappings.length}.`
    );
  }
  return [catalogModelToPreset(model, defaultMappings[0], provider)];
});

const CUSTOM_PRESETS: ModelPreset[] = [
  {
    id: "openai/custom",
    label: "OpenAI Custom Rates",
    provider: "openai",
    policy: "openai-auto",
    pricing: {
      input: 1,
      cachedInput: 0.1,
      output: 4
    },
    supportsFastMode: false,
    supportedThinkingLevels: ["off"],
    defaultThinkingLevel: "off",
    averageOutputTokens: { off: 300 },
    minCacheTokens: 1024,
    contextWindow: 128000,
    sourceNote: "Editable starter rates. Refresh against OpenAI pricing before external use."
  },
  {
    id: "anthropic/custom-sonnet",
    label: "Anthropic Custom Rates",
    provider: "anthropic",
    policy: "anthropic-5m",
    pricing: {
      input: 3,
      cachedInput: 0.3,
      cacheWrite5m: 3.75,
      cacheWrite1h: 6,
      output: 15
    },
    supportsFastMode: false,
    supportedThinkingLevels: ["off"],
    defaultThinkingLevel: "off",
    averageOutputTokens: { off: 300 },
    minCacheTokens: 1024,
    contextWindow: 200000,
    sourceNote: "Editable starter rates using Anthropic cache multipliers."
  }
];

const MODEL_PRESETS = [...CATALOG_PRESETS, ...CUSTOM_PRESETS];

export function modelById(modelId: string): ModelPreset {
  const canonicalId = LEGACY_MODEL_IDS[modelId] ?? modelId;
  const preset = MODEL_PRESETS.find((model) => model.id === canonicalId);
  if (!preset) throw new Error(`Unknown model preset: ${modelId}`);
  return preset;
}

export function clonePreset(modelId: string): ModelPreset {
  const preset = modelById(modelId);
  return {
    ...preset,
    pricing: { ...preset.pricing },
    fastModePricing: preset.fastModePricing ? { ...preset.fastModePricing } : undefined,
    supportedThinkingLevels: [...preset.supportedThinkingLevels],
    averageOutputTokens: { ...preset.averageOutputTokens }
  };
}

// Deprecated catalog models stay resolvable for saved embeds but leave the picker unless selected.
export function modelsForProvider(provider: Provider, selectedId?: string): ModelPreset[] {
  return MODEL_PRESETS.filter(
    (model) => model.provider === provider && (!model.deprecated || model.id === selectedId)
  );
}

export function defaultModelIdForProvider(provider: Provider): string {
  const fallback = modelsForProvider(provider)[0]?.id ?? MODEL_PRESETS[0].id;
  return MODEL_PRESETS.some((model) => model.id === DEFAULT_MODEL_BY_PROVIDER[provider])
    ? DEFAULT_MODEL_BY_PROVIDER[provider]
    : fallback;
}

export function defaultCacheHitProbabilityForModel(modelId: string): number {
  return DEFAULT_CACHE_HIT_PROBABILITY[modelById(modelId).provider];
}

export function pricingForModel(modelId: string, fastMode = false): ModelPricing {
  const model = modelById(modelId);
  const pricing = fastMode ? model.fastModePricing : model.pricing;
  if (!pricing) throw new Error(`${model.label} does not support Fast Mode.`);
  return { ...pricing };
}

export function thinkingLevelLabel(level: ThinkingLevel): string {
  if (level === "xhigh") return "Extra High";
  return level.charAt(0).toUpperCase() + level.slice(1);
}

function catalogModelToPreset(
  model: CatalogModel,
  mapping: CatalogProviderMapping,
  provider: Provider
): ModelPreset {
  const supportedThinkingLevels = mapping.supported_thinking_levels.map((level) => catalogThinkingLevel(level, model.id));
  if (supportedThinkingLevels.length === 0) {
    throw new Error(`Catalog model ${model.id} has no supported thinking levels.`);
  }

  const defaultThinkingLevel = catalogThinkingLevel(mapping.default_thinking_level, model.id);
  if (!supportedThinkingLevels.includes(defaultThinkingLevel)) {
    throw new Error(`Catalog model ${model.id} does not support its default thinking level.`);
  }
  const supportsFastMode = mapping.supports_fast_mode === true;
  if (supportsFastMode !== Boolean(mapping.fast_mode_cost)) {
    throw new Error(`Catalog model ${model.id} has inconsistent fast-mode metadata.`);
  }

  return {
    id: model.id,
    label: `${PROVIDER_LABELS[provider]} ${model.display_name}`,
    provider,
    deprecated: model.deprecated === true,
    policy: CACHE_POLICY_BY_PROVIDER[provider],
    pricing: catalogPricing(mapping.cost, provider),
    supportsFastMode,
    fastModePricing: mapping.fast_mode_cost ? catalogPricing(mapping.fast_mode_cost, provider) : undefined,
    supportedThinkingLevels,
    defaultThinkingLevel,
    averageOutputTokens: catalogOutputTokens(model.average_output_tokens, model.id),
    minCacheTokens: cacheMinimum(model.id, provider),
    contextWindow: mapping.context_window,
    sourceNote: "Dari router model catalog; cache mechanics follow the provider assumptions documented in CACHING.md."
  };
}

function catalogPricing(cost: CatalogCost, provider: Provider): ModelPricing {
  const pricing: ModelPricing = {
    input: cost.input,
    cachedInput: cost.cached_input,
    output: cost.output
  };
  if (provider === "anthropic") {
    pricing.cacheWrite5m = cost.cache_write;
    pricing.cacheWrite1h = cost.input * 2;
  } else if (cost.cache_write > 0) {
    pricing.cacheWrite = cost.cache_write;
  }
  return pricing;
}

function catalogOutputTokens(
  values: Record<string, number | undefined>,
  modelId: string
): Partial<Record<ThinkingLevel, number>> {
  return Object.fromEntries(
    Object.entries(values).map(([level, value]) => {
      if (typeof value !== "number" || !Number.isFinite(value) || value < 0) {
        throw new Error(`Catalog model ${modelId} has an invalid output-token estimate for ${level}.`);
      }
      return [catalogThinkingLevel(level, modelId), value];
    })
  );
}

function supportedCatalogProvider(provider: string, modelId: string): Provider | undefined {
  if (provider === "openai" || provider === "anthropic" || provider === "fireworks" || provider === "meta") {
    return provider;
  }
  if (provider === "openrouter" || provider === "xai" || provider === "google") return undefined;
  throw new Error(`Catalog model ${modelId} uses unsupported default provider ${provider}.`);
}

export function isThinkingLevel(level: string): level is ThinkingLevel {
  return (
    level === "off" ||
    level === "minimal" ||
    level === "low" ||
    level === "medium" ||
    level === "high" ||
    level === "xhigh" ||
    level === "max"
  );
}

function catalogThinkingLevel(level: string, modelId: string): ThinkingLevel {
  if (isThinkingLevel(level)) return level;
  throw new Error(`Catalog model ${modelId} uses unsupported thinking level ${level}.`);
}

function cacheMinimum(modelId: string, provider: Provider): number | undefined {
  if (provider === "openai") return 1024;
  if (provider === "anthropic") return ANTHROPIC_CACHE_MINIMUMS[modelId] ?? 1024;
  return undefined;
}
