import { HttpError } from "../http/errors";
import {
  contextWindowOverride,
  runtimeCompat,
  supportedThinkingLevelsOverride,
} from "../models/runtime_overrides";
import { nativeModelId, providerForModel } from "../models/ids";
import { buildContext } from "./pi_context";
import { buildOptions, supportedThinkingLevels } from "./pi_options";
import type { ModelPricing } from "../context/cost";
import type { InteractionRequest, ProviderIdentity } from "../interaction/types";
import type { ResolvedRouterModelConfig } from "../types";

const FIREWORKS_BASE_URL = "https://api.fireworks.ai/inference/v1";
const OPENAI_BASE_URL = "https://api.openai.com/v1";
const ANTHROPIC_BASE_URL = "https://api.anthropic.com";

type PiAi = {
  completeSimple: (model: Record<string, unknown>, context: Record<string, unknown>, options: Record<string, unknown>) => Promise<Record<string, unknown>>;
  streamSimple: (model: Record<string, unknown>, context: Record<string, unknown>, options: Record<string, unknown>) => AsyncIterable<Record<string, unknown>>;
  getModel?: (provider: string, id: string) => Record<string, unknown> | undefined;
  getSupportedThinkingLevels?: (model: Record<string, unknown>) => string[];
};

export type ModelRuntimeMetadata = {
  model: Record<string, unknown>;
  supportedThinkingLevels: string[];
};

export type ProviderCompletion = {
  message: Record<string, unknown>;
  source: ProviderIdentity;
};

export type ProviderEventStream = {
  events: AsyncIterable<Record<string, unknown>>;
  source: ProviderIdentity;
};

export type ModelMetadataLookup = (modelId: string, pricing?: ModelPricing | null) => ModelRuntimeMetadata;

let piAiPromise: Promise<PiAi> | null = null;

async function piAi(): Promise<PiAi> {
  piAiPromise ??= import("@mupt-ai/pi-ai") as unknown as Promise<PiAi>;
  return piAiPromise;
}

export async function completeInteractionModel(args: {
  model: string;
  request: InteractionRequest;
  apiKey: string;
  pricing?: ModelPricing | null;
  config?: ResolvedRouterModelConfig;
  sessionId?: string;
}): Promise<ProviderCompletion> {
  const pi = await piAi();
  const model = buildModel(pi, args.model, args.pricing, args.config);
  const source = modelIdentity(model);
  return {
    message: await pi.completeSimple(
      model,
      buildContext(args.request, source),
      buildOptions(args.request, args.apiKey, args.model, model, pi, args.sessionId)
    ),
    source,
  };
}

export async function streamInteractionModel(args: {
  model: string;
  request: InteractionRequest;
  apiKey: string;
  pricing?: ModelPricing | null;
  config?: ResolvedRouterModelConfig;
  sessionId?: string;
}): Promise<ProviderEventStream> {
  const pi = await piAi();
  const model = buildModel(pi, args.model, args.pricing, args.config);
  const source = modelIdentity(model);
  return {
    events: pi.streamSimple(
      model,
      buildContext(args.request, source),
      buildOptions(args.request, args.apiKey, args.model, model, pi, args.sessionId)
    ),
    source,
  };
}

export async function modelContextWindow(modelId: string): Promise<number | null> {
  const pi = await piAi();
  const provider = providerForModel(modelId);
  const nativeId = nativeModelId(modelId);
  const registered = resolveModelMetadata(pi, provider, modelId, nativeId);
  return contextWindowForModel(modelId, registered);
}

export async function modelMetadataLookup(
  configs?: Record<string, ResolvedRouterModelConfig>
): Promise<ModelMetadataLookup> {
  const pi = await piAi();
  return (modelId: string, pricing?: ModelPricing | null) => {
    const model = buildModel(pi, modelId, pricing, configs?.[modelId]);
    return {
      model,
      supportedThinkingLevels: supportedThinkingLevels(model, pi),
    };
  };
}

export function buildModel(
  pi: PiAi,
  modelId: string,
  pricing?: ModelPricing | null,
  config?: ResolvedRouterModelConfig
): Record<string, unknown> {
  const provider = config?.provider ?? providerForModel(modelId);
  const nativeId = config?.native_model_id ?? nativeModelId(modelId);
  const registered = resolveModelMetadata(pi, provider, modelId, nativeId);
  const id = registered?.id ?? (provider === "anthropic" ? nativeId.replace(/(?<=\d)\.(?=\d)/g, "-") : nativeId);
  const price = pricing ?? modelPricingFromConfig(config) ?? null;
  const supportedThinkingLevels = supportedThinkingLevelsOverride(modelId);
  const api = config?.api ?? registered?.api ?? defaultApi(provider);
  const baseUrl = config?.base_url ?? registered?.baseUrl ?? defaultBaseUrl(provider);
  if (!baseUrl) {
    throw new HttpError(502, `No base URL is configured for provider ${provider}.`, "provider_configuration_error");
  }
  const contextWindow = contextWindowForModel(modelId, registered, config) ?? 128000;
  const compat = runtimeCompat(provider, registered);
  return {
    ...(registered ?? {}),
    ...(compat !== undefined ? { compat } : {}),
    id,
    name: registered?.name ?? id,
    provider,
    api,
    baseUrl,
    reasoning: registered?.reasoning ?? false,
    input: registered?.input ?? ["text"],
    cost: price ?? registered?.cost ?? { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
    contextWindow,
    maxTokens: registered?.maxTokens ?? contextWindow,
    ...(supportedThinkingLevels ? { supportedThinkingLevels } : {}),
  };
}

function resolveModelMetadata(
  pi: PiAi,
  provider: string,
  modelId: string,
  nativeId: string
): Record<string, unknown> | undefined {
  return pi.getModel?.(provider, nativeId) ?? pi.getModel?.(provider, modelId);
}

function contextWindowForModel(
  modelId: string,
  registered: Record<string, unknown> | undefined,
  config?: ResolvedRouterModelConfig
): number | null {
  const registeredWindow = typeof registered?.contextWindow === "number" ? registered.contextWindow : null;
  const configWindow = typeof config?.context_window === "number" ? config.context_window : null;
  const override = contextWindowOverride(modelId);
  const configured = configWindow ?? registeredWindow;
  if (override === undefined) return configured;
  return Math.max(configured ?? 0, override);
}

function modelPricingFromConfig(config: ResolvedRouterModelConfig | undefined): ModelPricing | null {
  if (!config?.cost || typeof config.cost.input !== "number" || typeof config.cost.output !== "number") return null;
  return {
    input: config.cost.input,
    output: config.cost.output,
    cacheRead: config.cost.cached_input ?? config.cost.input,
    cacheWrite: config.cost.cache_write ?? config.cost.input,
  };
}

function defaultApi(provider: string): string {
  if (provider === "openai") return "openai-responses";
  if (provider === "anthropic") return "anthropic-messages";
  return "openai-completions";
}

function defaultBaseUrl(provider: string): string | null {
  if (provider === "openai") return OPENAI_BASE_URL;
  if (provider === "anthropic") return ANTHROPIC_BASE_URL;
  if (provider === "fireworks") return FIREWORKS_BASE_URL;
  return null;
}

function modelIdentity(model: Record<string, unknown>): ProviderIdentity {
  if (typeof model.provider !== "string" || typeof model.api !== "string" || typeof model.id !== "string") {
    throw new HttpError(502, "Selected model metadata is missing provider identity.", "provider_configuration_error");
  }
  return { provider: model.provider, api: model.api, model: model.id };
}
