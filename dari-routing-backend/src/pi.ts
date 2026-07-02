import { nativeModelId, providerForModel } from "./model";
import { buildContext } from "./pi_context";
import { buildOptions, supportedThinkingLevels } from "./pi_options";
import type { ModelPricing, PricingLookup } from "./cost";
import type { ChatCompletionRequest } from "./types";

const BASETEN_BASE_URL = "https://inference.baseten.co/v1";
const FIREWORKS_BASE_URL = "https://api.fireworks.ai/inference/v1";
const OPENAI_BASE_URL = "https://api.openai.com/v1";
const ANTHROPIC_BASE_URL = "https://api.anthropic.com";
const MODEL_CONTEXT_OVERRIDES: Record<string, number> = {
  "anthropic/claude-fable-5": 1_000_000,
};
const MODEL_SUPPORTED_THINKING_LEVEL_OVERRIDES: Record<string, string[]> = {
  "anthropic/claude-fable-5": ["medium", "high", "xhigh"],
};

const BASETEN_MODEL_METADATA: Record<string, Record<string, unknown>> = {
  "deepseek-ai/DeepSeek-V4-Pro": basetenModel("deepseek-ai/DeepSeek-V4-Pro", "DeepSeek V4 Pro", 1.74, 3.48, 0.145, 131_000, ["text"], ["low", "medium", "high", "xhigh"]),
  "zai-org/GLM-5.2": basetenModel("zai-org/GLM-5.2", "GLM 5.2", 1.5, 4.5, 0.3, 131_000, ["text"], ["off", "minimal", "low", "medium", "high"]),
  "zai-org/GLM-5.1": basetenModel("zai-org/GLM-5.1", "GLM 5.1", 1.3, 4.3, 0.26, 202_000, ["text"], ["off", "minimal", "low", "medium", "high"]),
  "moonshotai/Kimi-K2.7-Code": basetenModel("moonshotai/Kimi-K2.7-Code", "Kimi K2.7 Code", 0.95, 4, 0.16, 262_000, ["text"], ["off", "low", "medium", "high"]),
  "moonshotai/Kimi-K2.6": basetenModel("moonshotai/Kimi-K2.6", "Kimi K2.6", 0.95, 4, 0.16, 262_000, ["text", "image"], ["off", "low", "medium", "high"]),
  "nvidia/NVIDIA-Nemotron-3-Ultra-550B-A55B": basetenModel(
    "nvidia/NVIDIA-Nemotron-3-Ultra-550B-A55B",
    "Nemotron Ultra",
    0.6,
    2.4,
    0.12,
    202_000,
    ["text"],
    ["off", "low", "medium", "high"]
  ),
  "nvidia/Nemotron-120B-A12B": basetenModel("nvidia/Nemotron-120B-A12B", "Nemotron Super", 0.3, 0.75, 0.06, 202_000, ["text"], ["off", "low", "medium", "high"]),
  "openai/gpt-oss-120b": basetenModel("openai/gpt-oss-120b", "OpenAI GPT OSS 120B", 0.1, 0.5, 0, 128_000, ["text"], ["low", "medium", "high"]),
};

const FIREWORKS_MODEL_METADATA: Record<string, Record<string, unknown>> = {
  "glm-5p2": fireworksModel("accounts/fireworks/models/glm-5p2", "GLM 5.2", 1.4, 4.4, 0.26, 1_000_000, ["text"], ["off", "minimal", "low", "medium", "high"]),
  "accounts/fireworks/models/glm-5p2": fireworksModel("accounts/fireworks/models/glm-5p2", "GLM 5.2", 1.4, 4.4, 0.26, 1_000_000, ["text"], ["off", "minimal", "low", "medium", "high"]),
};

function basetenModel(
  id: string,
  name: string,
  inputCost: number,
  outputCost: number,
  cacheReadCost: number,
  contextWindow: number,
  input: string[],
  supportedThinkingLevels: string[]
): Record<string, unknown> {
  return {
    id,
    name,
    provider: "baseten",
    api: "openai-completions",
    baseUrl: BASETEN_BASE_URL,
    reasoning: true,
    input,
    cost: { input: inputCost, output: outputCost, cacheRead: cacheReadCost, cacheWrite: 0 },
    contextWindow,
    maxTokens: contextWindow,
    supportedThinkingLevels,
  };
}

function fireworksModel(
  id: string,
  name: string,
  inputCost: number,
  outputCost: number,
  cacheReadCost: number,
  contextWindow: number,
  input: string[],
  supportedThinkingLevels: string[]
): Record<string, unknown> {
  return {
    id,
    name,
    provider: "fireworks",
    api: "openai-completions",
    baseUrl: FIREWORKS_BASE_URL,
    reasoning: true,
    input,
    cost: { input: inputCost, output: outputCost, cacheRead: cacheReadCost, cacheWrite: 0 },
    contextWindow,
    maxTokens: contextWindow,
    supportedThinkingLevels,
  };
}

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
  sessionId?: string;
}): Promise<Record<string, unknown>> {
  const pi = await piAi();
  const model = buildModel(pi, args.model, args.pricing);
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
  sessionId?: string;
}): Promise<AsyncIterable<Record<string, unknown>>> {
  const pi = await piAi();
  const model = buildModel(pi, args.model, args.pricing);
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

export async function modelMetadataLookup(): Promise<ModelMetadataLookup> {
  const pi = await piAi();
  return (modelId: string, pricing?: ModelPricing | null) => {
    const model = buildModel(pi, modelId, pricing);
    return {
      model,
      supportedThinkingLevels: supportedThinkingLevels(model, pi),
    };
  };
}

// Registry or verified Baseten metadata pricing: unknown models yield null,
// never the zero-cost fallback buildModel uses for execution.
export async function modelPricingLookup(): Promise<PricingLookup> {
  const pi = await piAi();
  return (modelId: string): ModelPricing | null => {
    const provider = providerForModel(modelId);
    const nativeId = nativeModelId(modelId);
    const registered = resolveModelMetadata(pi, provider, modelId, nativeId);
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

function buildModel(pi: PiAi, modelId: string, pricing?: ModelPricing | null): Record<string, unknown> {
  const provider = providerForModel(modelId);
  const nativeId = nativeModelId(modelId);
  const registered = resolveModelMetadata(pi, provider, modelId, nativeId);
  const id = registered?.id ?? (provider === "anthropic" ? nativeId.replace(/(?<=\d)\.(?=\d)/g, "-") : nativeId);
  const price = pricing ?? null;
  const supportedThinkingLevels = MODEL_SUPPORTED_THINKING_LEVEL_OVERRIDES[modelId];
  return {
    ...(registered ?? {}),
    id,
    name: registered?.name ?? id,
    provider,
    api: registered?.api ?? defaultApi(provider),
    baseUrl: registered?.baseUrl ?? defaultBaseUrl(provider),
    reasoning: registered?.reasoning ?? false,
    input: registered?.input ?? ["text"],
    cost: registered?.cost ?? price ?? { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
    contextWindow: contextWindowForModel(modelId, registered) ?? 128000,
    maxTokens: registered?.maxTokens ?? 16384,
    ...(supportedThinkingLevels ? { supportedThinkingLevels } : {}),
  };
}

function resolveModelMetadata(
  pi: PiAi,
  provider: string,
  modelId: string,
  nativeId: string
): Record<string, unknown> | undefined {
  return providerModelMetadata(provider, nativeId) ?? pi.getModel?.(provider, nativeId) ?? pi.getModel?.(provider, modelId);
}

function providerModelMetadata(provider: string, nativeId: string): Record<string, unknown> | undefined {
  if (provider === "baseten") return BASETEN_MODEL_METADATA[nativeId];
  if (provider === "fireworks") return FIREWORKS_MODEL_METADATA[nativeId];
  return undefined;
}

function contextWindowForModel(modelId: string, registered: Record<string, unknown> | undefined): number | null {
  const registeredWindow = typeof registered?.contextWindow === "number" ? registered.contextWindow : null;
  const override = MODEL_CONTEXT_OVERRIDES[modelId];
  if (override === undefined) return registeredWindow;
  return Math.max(registeredWindow ?? 0, override);
}

function defaultApi(provider: string): string {
  if (provider === "openai") return "openai-responses";
  if (provider === "anthropic") return "anthropic-messages";
  return "openai-completions";
}

function defaultBaseUrl(provider: string): string {
  if (provider === "openai") return OPENAI_BASE_URL;
  if (provider === "anthropic") return ANTHROPIC_BASE_URL;
  if (provider === "fireworks") return FIREWORKS_BASE_URL;
  return BASETEN_BASE_URL;
}
