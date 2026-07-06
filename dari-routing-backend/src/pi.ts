import { HttpError } from "./errors";
import { nativeModelId, providerForModel } from "./model";
import { buildContext } from "./pi_context";
import { buildOptions, supportedThinkingLevels } from "./pi_options";
import type { ModelPricing, PricingLookup } from "./cost";
import { isRecord } from "./types";
import type { ChatCompletionRequest, ResolvedRouterModelConfig } from "./types";

const FIREWORKS_BASE_URL = "https://api.fireworks.ai/inference/v1";
const OPENAI_BASE_URL = "https://api.openai.com/v1";
const ANTHROPIC_BASE_URL = "https://api.anthropic.com";
const MODEL_CONTEXT_OVERRIDES: Record<string, number> = {
  "anthropic/claude-fable-5": 1_000_000,
};
const MODEL_SUPPORTED_THINKING_LEVEL_OVERRIDES: Record<string, string[]> = {
  "anthropic/claude-fable-5": ["medium", "high", "xhigh"],
  "fireworks/zai-org/GLM-5.2": ["off", "minimal", "low", "medium", "high"],
};

const FIREWORKS_GLM_5_2_PRICING: ModelPricing = {
  input: 1.4,
  output: 4.4,
  cacheRead: 0.14,
  cacheWrite: 0,
};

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

export type ModelMetadataLookup = (modelId: string, pricing?: ModelPricing | null) => ModelRuntimeMetadata;

let piAiPromise: Promise<PiAi> | null = null;

async function piAi(): Promise<PiAi> {
  piAiPromise ??= import("@mupt-ai/pi-ai") as unknown as Promise<PiAi>;
  return piAiPromise;
}

export async function completeModel(args: {
  model: string;
  request: ChatCompletionRequest;
  apiKey: string;
  pricing?: ModelPricing | null;
  config?: ResolvedRouterModelConfig;
  sessionId?: string;
}): Promise<Record<string, unknown>> {
  const pi = await piAi();
  const model = buildModel(pi, args.model, args.pricing, args.config);
  return await pi.completeSimple(
    model,
    buildContext(args.request),
    buildOptions(args.request, args.apiKey, args.model, model, pi, args.sessionId)
  );
}

export async function streamModel(args: {
  model: string;
  request: ChatCompletionRequest;
  apiKey: string;
  pricing?: ModelPricing | null;
  config?: ResolvedRouterModelConfig;
  sessionId?: string;
}): Promise<AsyncIterable<Record<string, unknown>>> {
  const pi = await piAi();
  const model = buildModel(pi, args.model, args.pricing, args.config);
  return pi.streamSimple(
    model,
    buildContext(args.request),
    buildOptions(args.request, args.apiKey, args.model, model, pi, args.sessionId)
  );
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

// Registry pricing only: unknown models yield null, never the zero-cost
// fallback buildModel uses for execution. Router catalog prices are merged by
// the server after resolving the selected router.
export async function modelPricingLookup(
  configs?: Record<string, ResolvedRouterModelConfig>
): Promise<PricingLookup> {
  const pi = await piAi();
  return (modelId: string): ModelPricing | null => {
    const config = configs?.[modelId];
    const provider = config?.provider ?? providerForModel(modelId);
    const nativeId = config?.native_model_id ?? nativeModelId(modelId);
    const override = pricingOverride(modelId, nativeId);
    if (override) return override;
    const registered = resolveModelMetadata(pi, provider, modelId, nativeId);
    const configured = modelPricingFromConfig(modelId, config, registered);
    if (configured) return configured;
    const cost = registered?.cost as Partial<ModelPricing> | undefined;
    if (!cost || typeof cost.input !== "number" || typeof cost.output !== "number") return null;
    return {
      input: cost.input,
      output: cost.output,
      cacheRead: typeof cost.cacheRead === "number" ? cost.cacheRead : 0,
      cacheWrite: typeof cost.cacheWrite === "number" ? cost.cacheWrite : 0,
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
  const price = pricing ?? modelPricingFromConfig(modelId, config) ?? null;
  const supportedThinkingLevels = MODEL_SUPPORTED_THINKING_LEVEL_OVERRIDES[modelId];
  const api = config?.api ?? registered?.api ?? defaultApi(provider);
  const baseUrl = config?.base_url ?? registered?.baseUrl ?? defaultBaseUrl(provider);
  if (!baseUrl) {
    throw new HttpError(502, `No base URL is configured for provider ${provider}.`, "provider_configuration_error");
  }
  const contextWindow = contextWindowForModel(modelId, registered, config) ?? 128000;
  // Fireworks needs two compat defaults pi-ai does not detect for it:
  // serverless cache hits ride on session-affinity headers pi-ai only sends
  // when compat asks for them, and several Fireworks chat templates (e.g.
  // DeepSeek) silently drop developer-role messages, so system prompts must
  // go out under the system role. Registry-declared compat keys still win.
  const compat =
    provider === "fireworks"
      ? {
          sendSessionAffinityHeaders: true,
          supportsDeveloperRole: false,
          ...(isRecord(registered?.compat) ? registered.compat : {}),
        }
      : registered?.compat;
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
  const override = MODEL_CONTEXT_OVERRIDES[modelId];
  const configured = configWindow ?? registeredWindow;
  if (override === undefined) return configured;
  return Math.max(configured ?? 0, override);
}

function modelPricingFromConfig(
  modelId: string,
  config: ResolvedRouterModelConfig | undefined,
  registered?: Record<string, unknown>
): ModelPricing | null {
  if (!config?.cost || typeof config.cost.input !== "number" || typeof config.cost.output !== "number") return null;
  const override = pricingOverride(modelId, config.native_model_id);
  const registryCost = registered?.cost as Partial<ModelPricing> | undefined;
  return {
    input: config.cost.input,
    output: config.cost.output,
    cacheRead: override?.cacheRead ?? registryCost?.cacheRead ?? config.cost.input,
    cacheWrite: override?.cacheWrite ?? registryCost?.cacheWrite ?? config.cost.input,
  };
}

function pricingOverride(modelId: string, nativeId?: string): ModelPricing | null {
  if (
    modelId === "fireworks/zai-org/GLM-5.2" ||
    nativeId === "accounts/fireworks/models/glm-5p2" ||
    nativeId === "glm-5p2"
  ) {
    return FIREWORKS_GLM_5_2_PRICING;
  }
  return null;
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
