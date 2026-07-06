import type { ModelPreset, Provider } from "./types";

export const DEFAULT_CACHE_HIT_PROBABILITY: Record<Provider, number> = {
  openai: 0.95,
  anthropic: 0.99,
  fireworks: 0.88
};

export const DEFAULT_MODEL_BY_PROVIDER: Record<Provider, string> = {
  openai: "openai/gpt-5.5",
  anthropic: "anthropic/claude-fable-5",
  fireworks: "fireworks/glm-5p2"
};

export const PROVIDER_LABELS: Record<Provider, string> = {
  openai: "OpenAI",
  anthropic: "Anthropic",
  fireworks: "Fireworks"
};

// Model label without its leading provider name (e.g. "OpenAI GPT-5.4" → "GPT-5.4").
export function shortModelLabel(model: ModelPreset): string {
  const prefix = `${PROVIDER_LABELS[model.provider]} `;
  return model.label.startsWith(prefix) ? model.label.slice(prefix.length) : model.label;
}

export const MODEL_PRESETS: ModelPreset[] = [
  {
    id: "openai/gpt-5.5",
    label: "OpenAI GPT-5.5",
    provider: "openai",
    policy: "openai-auto",
    pricing: {
      input: 5,
      cachedInput: 0.5,
      output: 30
    },
    minCacheTokens: 1024,
    contextWindow: 1000000,
    sourceNote: "OpenAI API pricing page, standard tier and standard context, checked 2026-06-23."
  },
  {
    id: "openai/gpt-5.4",
    label: "OpenAI GPT-5.4",
    provider: "openai",
    policy: "openai-auto",
    pricing: {
      input: 2.5,
      cachedInput: 0.25,
      output: 15
    },
    minCacheTokens: 1024,
    contextWindow: 1000000,
    sourceNote: "OpenAI API pricing page, standard tier and standard context, checked 2026-06-23."
  },
  {
    id: "openai/gpt-5.4-mini",
    label: "OpenAI GPT-5.4 Mini",
    provider: "openai",
    policy: "openai-auto",
    pricing: {
      input: 0.75,
      cachedInput: 0.075,
      output: 4.5
    },
    minCacheTokens: 1024,
    contextWindow: 400000,
    sourceNote: "OpenAI API pricing page, standard tier, checked 2026-06-23."
  },
  {
    id: "anthropic/claude-fable-5",
    label: "Anthropic Claude Fable 5",
    provider: "anthropic",
    policy: "anthropic-5m",
    pricing: {
      input: 10,
      cachedInput: 1,
      cacheWrite5m: 12.5,
      cacheWrite1h: 20,
      output: 50
    },
    minCacheTokens: 512,
    contextWindow: 1000000,
    sourceNote: "Anthropic pricing page and prompt caching docs, checked 2026-07-01."
  },
  {
    id: "anthropic/claude-opus-4-8",
    label: "Anthropic Claude Opus 4.8",
    provider: "anthropic",
    policy: "anthropic-5m",
    pricing: {
      input: 5,
      cachedInput: 0.5,
      cacheWrite5m: 6.25,
      cacheWrite1h: 10,
      output: 25
    },
    minCacheTokens: 1024,
    contextWindow: 1000000,
    sourceNote: "Anthropic pricing page and prompt caching docs, checked 2026-06-23."
  },
  {
    id: "anthropic/claude-sonnet-4-6",
    label: "Anthropic Claude Sonnet 4.6",
    provider: "anthropic",
    policy: "anthropic-5m",
    pricing: {
      input: 3,
      cachedInput: 0.3,
      cacheWrite5m: 3.75,
      cacheWrite1h: 6,
      output: 15
    },
    minCacheTokens: 1024,
    contextWindow: 1000000,
    sourceNote: "Anthropic pricing page and prompt caching docs, checked 2026-06-23."
  },
  {
    id: "anthropic/claude-haiku-4-5",
    label: "Anthropic Claude Haiku 4.5",
    provider: "anthropic",
    policy: "anthropic-5m",
    pricing: {
      input: 1,
      cachedInput: 0.1,
      cacheWrite5m: 1.25,
      cacheWrite1h: 2,
      output: 5
    },
    minCacheTokens: 4096,
    contextWindow: 200000,
    sourceNote: "Anthropic pricing page and prompt caching docs, checked 2026-06-23."
  },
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
    minCacheTokens: 1024,
    contextWindow: 200000,
    sourceNote: "Editable starter rates using Anthropic cache multipliers."
  },
  {
    id: "fireworks/glm-5p2",
    label: "Fireworks GLM 5.2",
    provider: "fireworks",
    policy: "fireworks-auto",
    pricing: {
      input: 1.4,
      cachedInput: 0.14,
      output: 4.4
    },
    contextWindow: 1040000,
    sourceNote: "Fireworks serverless pricing and model page, standard serving path, checked 2026-06-30."
  },
  {
    id: "fireworks/deepseek-v4-pro",
    label: "Fireworks DeepSeek V4-Pro",
    provider: "fireworks",
    policy: "fireworks-auto",
    pricing: {
      input: 1.74,
      cachedInput: 0.145,
      output: 3.48
    },
    contextWindow: 1040000,
    sourceNote: "Fireworks serverless pricing table, standard serving path, checked 2026-06-30."
  },
  {
    id: "fireworks/deepseek-v4-flash",
    label: "Fireworks DeepSeek V4 Flash",
    provider: "fireworks",
    policy: "fireworks-auto",
    pricing: {
      input: 0.14,
      cachedInput: 0.028,
      output: 0.28
    },
    contextWindow: 1040000,
    sourceNote: "Fireworks serverless pricing table, standard serving path, checked 2026-07-01."
  },
  {
    id: "fireworks/nemotron-3-ultra-nvfp4",
    label: "Fireworks Nemotron 3 Ultra NVFP4",
    provider: "fireworks",
    policy: "fireworks-auto",
    pricing: {
      input: 0.6,
      cachedInput: 0.12,
      output: 2.4
    },
    contextWindow: 262000,
    sourceNote: "Fireworks serverless pricing and model page, standard serving path, checked 2026-06-30."
  },
];

export function modelById(modelId: string): ModelPreset {
  const preset = MODEL_PRESETS.find((model) => model.id === modelId);
  if (!preset) throw new Error(`Unknown model preset: ${modelId}`);
  return preset;
}

export function clonePreset(modelId: string): ModelPreset {
  const preset = modelById(modelId);
  return {
    ...preset,
    pricing: { ...preset.pricing }
  };
}

export function modelsForProvider(provider: Provider): ModelPreset[] {
  return MODEL_PRESETS.filter((model) => model.provider === provider);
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
