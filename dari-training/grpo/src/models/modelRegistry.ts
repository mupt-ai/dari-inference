import { getModels, getProviders, type KnownProvider, type Model } from "@earendil-works/pi-ai";
import { isSandboxThinkingLevel } from "../agent/thinking.js";
import type { ModelRef } from "../types.js";
import { codexAuthFilePath, getCodexAccessToken } from "./codexAuth.js";

export const FIREWORKS_PROVIDER = "fireworks";
export const OPENAI_PROVIDER = "openai";
export const ANTHROPIC_PROVIDER = "anthropic";
export const OPENAI_CODEX_PROVIDER = "openai-codex";

const SUPPORTED_NATIVE_PROVIDERS = new Set([FIREWORKS_PROVIDER, OPENAI_PROVIDER, ANTHROPIC_PROVIDER]);

const PRODUCTION_MODEL_FALLBACKS = new Map<string, Model<any>>([
  [
    "openai/gpt-5.6-sol",
    {
      id: "gpt-5.6-sol",
      name: "GPT-5.6 Sol",
      api: "openai-responses",
      provider: OPENAI_PROVIDER,
      baseUrl: "https://api.openai.com/v1",
      reasoning: true,
      thinkingLevelMap: {
        off: "none",
        minimal: null,
        xhigh: "xhigh",
        max: "max",
      } as Model<any>["thinkingLevelMap"] & Record<"max", string>,
      input: ["text", "image"],
      cost: {
        input: 4,
        output: 20,
        cacheRead: 0.4,
        cacheWrite: 5,
      },
      contextWindow: 1_050_000,
      maxTokens: 128_000,
    },
  ],
]);

// ChatGPT-subscription (Codex) variants of the gpt-5.6 executors, used when
// OPENAI_CODEX_AUTH_FILE is set. Same routing slug and scoring identity as
// the platform-API models; only transport and auth differ. Costs stay at
// list price so budget accounting is conservative for subscription-served
// tokens. Definitions mirror pi-ai 0.84's openai-codex catalog.
const CODEX_MODEL_DEFINITIONS = new Map<string, Model<any>>(
  (
    [
      ["gpt-5.6-sol", "GPT-5.6 Sol", { input: 4, output: 20, cacheRead: 0.4, cacheWrite: 5 }],
      ["gpt-5.6-terra", "GPT-5.6 Terra", { input: 2, output: 12, cacheRead: 0.2, cacheWrite: 2.5 }],
      ["gpt-5.6-luna", "GPT-5.6 Luna", { input: 0.2, output: 1.2, cacheRead: 0.02, cacheWrite: 0.25 }],
    ] as const
  ).map(([id, name, cost]) => [
    id,
    {
      id,
      name,
      api: "openai-codex-responses",
      provider: OPENAI_CODEX_PROVIDER,
      baseUrl: "https://chatgpt.com/backend-api",
      reasoning: true,
      thinkingLevelMap: {
        xhigh: "xhigh",
        max: "max",
        minimal: "low",
      } as Model<any>["thinkingLevelMap"] & Record<"max", string>,
      input: ["text", "image"],
      cost,
      contextWindow: 272_000,
      maxTokens: 128_000,
    } as Model<any>,
  ]),
);

const FIREWORKS_MODEL_ALIASES = new Map<string, string>([
  ...fireworksModelAliases("deepseek-v4-flash", ["deepseek-ai/deepseek-v4-flash"]),
  ...fireworksModelAliases("deepseek-v4-pro", ["deepseek-ai/deepseek-v4-pro"]),
  ...fireworksModelAliases("glm-5p2", ["glm-5.2", "glm-5-2", "zai-org/glm-5.2", "zai-org/glm-5.2-fp8"]),
  ...fireworksModelAliases("qwen3p7-plus", ["qwen3.7-plus", "qwen/qwen3p7-plus", "qwen/qwen3.7-plus"]),
]);

export function parseModelSpec(spec: string): ModelRef {
  const trimmed = spec.trim();
  if (!trimmed) throw new Error("Empty model spec");

  const slash = trimmed.indexOf("/");
  const colon = trimmed.indexOf(":");
  const delimiter = firstDelimiter(slash, colon);
  if (delimiter < 0) {
    throw new Error(`Model spec must look like provider/<model> or provider:<model>, got ${spec}`);
  }

  const provider = trimmed.slice(0, delimiter).toLowerCase();
  const rawModel = trimmed.slice(delimiter + 1);
  const apiDelimiter = rawModel.lastIndexOf("@");
  const modelWithThinking = apiDelimiter < 0 ? rawModel : rawModel.slice(0, apiDelimiter);
  const { model, thinkingLevel } = parseThinkingLevelSuffix(modelWithThinking);
  if (!provider || !model) {
    throw new Error(`Model spec must include both provider and model, got ${spec}`);
  }
  if (!SUPPORTED_NATIVE_PROVIDERS.has(provider)) {
    throw new Error(`Unsupported model provider ${provider}. Use one of: ${[...SUPPORTED_NATIVE_PROVIDERS].join(", ")}.`);
  }
  if (apiDelimiter >= 0) {
    throw new Error(`Model specs do not support endpoint suffixes, got ${spec}`);
  }
  return { provider, model, ...(thinkingLevel === undefined ? {} : { thinkingLevel }) };
}

/**
 * Names a model the production router chose. The routed runtime executes it,
 * so any provider namespace is valid here, unlike a natively executed spec.
 */
export function routedModelRef(model: string, reasoningEffort: string): ModelRef {
  const slash = model.indexOf("/");
  if (slash <= 0 || slash === model.length - 1) {
    throw new Error(`Routed model must look like provider/<model>, got ${model}`);
  }
  const effort = reasoningEffort.trim().toLowerCase();
  if (!isSandboxThinkingLevel(effort)) {
    throw new Error(`Routed model ${model} has an unknown reasoning effort ${reasoningEffort}`);
  }
  return { provider: model.slice(0, slash).toLowerCase(), model: model.slice(slash + 1), thinkingLevel: effort };
}

export function parseModelSpecs(specs: string): ModelRef[] {
  return specs
    .split(",")
    .map((spec) => spec.trim())
    .filter(Boolean)
    .map(parseModelSpec);
}

export function formatModelRef(model: ModelRef): string {
  return `${model.provider}/${model.model}${model.thinkingLevel === undefined ? "" : `:${model.thinkingLevel}`}`;
}

export function canonicalModelRef(model: ModelRef): ModelRef {
  if (model.provider !== FIREWORKS_PROVIDER) return model;
  return { ...model, model: resolveFireworksModelId(model.model) };
}

export function getModelApiKey(provider: string): string | undefined | Promise<string | undefined> {
  switch (provider) {
    case FIREWORKS_PROVIDER:
      return envValue("FIREWORKS_API_KEY");
    case OPENAI_PROVIDER:
      return envValue("OPENAI_API_KEY");
    case OPENAI_CODEX_PROVIDER:
      return getCodexAccessToken();
    case ANTHROPIC_PROVIDER:
      return envValue("ANTHROPIC_OAUTH_TOKEN") ?? envValue("ANTHROPIC_API_KEY");
    default:
      return undefined;
  }
}

export function resolveModel(ref: ModelRef): Model<any> {
  const endpointSuffix = (ref as { api?: unknown }).api;
  if (endpointSuffix !== undefined) {
    throw new Error(`Model refs do not support endpoint suffixes, got ${formatModelRef(ref)}@${String(endpointSuffix)}`);
  }
  if (!SUPPORTED_NATIVE_PROVIDERS.has(ref.provider)) {
    throw new Error(`Unsupported model provider ${ref.provider}. Use one of: ${[...SUPPORTED_NATIVE_PROVIDERS].join(", ")}.`);
  }
  if (!isKnownProvider(ref.provider)) {
    throw new Error(`Unknown provider ${ref.provider}. Known providers: ${getProviders().join(", ")}`);
  }

  const provider = ref.provider;
  const resolvedId = provider === FIREWORKS_PROVIDER ? resolveFireworksModelId(ref.model) : ref.model;
  if (provider === OPENAI_PROVIDER && codexAuthFilePath() !== undefined) {
    const codexModel = CODEX_MODEL_DEFINITIONS.get(resolvedId);
    if (codexModel !== undefined) return codexModel;
  }
  const providerModels = getModels(provider);
  const model = providerModels.find((candidate) => candidate.id === resolvedId);
  const productionFallback = PRODUCTION_MODEL_FALLBACKS.get(`${provider}/${resolvedId}`);
  if (productionFallback !== undefined) return productionFallback;
  if (!model) {
    const aliasHint = provider === FIREWORKS_PROVIDER ? ` Use a Fireworks model ID or one of: ${fireworksAliasList()}.` : "";
    const known = providerModels
      .map((candidate) => candidate.id)
      .slice(0, 30)
      .join(", ");
    throw new Error(`Unknown ${provider} model ${formatModelRef(ref)}.${aliasHint} First known ${provider} models: ${known}`);
  }

  return model as Model<any>;
}

function parseThinkingLevelSuffix(model: string): { model: string; thinkingLevel?: ModelRef["thinkingLevel"] } {
  const delimiter = model.lastIndexOf(":");
  if (delimiter < 0) return { model };
  const suffix = model.slice(delimiter + 1).trim().toLowerCase();
  if (!isSandboxThinkingLevel(suffix)) return { model };
  return { model: model.slice(0, delimiter), thinkingLevel: suffix };
}

function firstDelimiter(slash: number, colon: number): number {
  if (slash < 0) return colon;
  if (colon < 0) return slash;
  return Math.min(slash, colon);
}

function isKnownProvider(provider: string): provider is KnownProvider {
  return (getProviders() as readonly string[]).includes(provider);
}

function resolveFireworksModelId(model: string): string {
  const trimmed = model.trim();
  return FIREWORKS_MODEL_ALIASES.get(trimmed.toLowerCase()) ?? trimmed;
}

function fireworksModelAliases(modelId: string, aliases: readonly string[]): Array<[string, string]> {
  const resolvedId = `accounts/fireworks/models/${modelId}`;
  return [modelId, ...aliases].map((alias): [string, string] => [alias, resolvedId]);
}

function fireworksAliasList(): string {
  return [...FIREWORKS_MODEL_ALIASES.keys()]
    .map((alias) => `${FIREWORKS_PROVIDER}/${alias}`)
    .join(", ");
}

function envValue(name: string): string | undefined {
  const value = process.env[name]?.trim();
  return value ? value : undefined;
}
