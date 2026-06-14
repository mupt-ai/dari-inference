import { nativeModelId, providerForModel } from "./model";
import { buildContext } from "./pi_context";
import { buildOptions } from "./pi_options";
import type { ModelPricing, PricingLookup } from "./cost";
import type { ChatCompletionRequest } from "./types";

const OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1";
const OPENAI_BASE_URL = "https://api.openai.com/v1";
const ANTHROPIC_BASE_URL = "https://api.anthropic.com";
const MODEL_CONTEXT_OVERRIDES: Record<string, number> = {
  "anthropic/claude-fable-5": 1_000_000,
  "openrouter/anthropic/claude-fable-5": 1_000_000,
};

type PiAi = {
  completeSimple: (model: Record<string, unknown>, context: Record<string, unknown>, options: Record<string, unknown>) => Promise<Record<string, unknown>>;
  streamSimple: (model: Record<string, unknown>, context: Record<string, unknown>, options: Record<string, unknown>) => AsyncIterable<Record<string, unknown>>;
  getModel?: (provider: string, id: string) => Record<string, unknown> | undefined;
  getSupportedThinkingLevels?: (model: Record<string, unknown>) => string[];
};

let piAiPromise: Promise<PiAi> | null = null;

async function piAi(): Promise<PiAi> {
  piAiPromise ??= import("@mupt-ai/pi-ai") as unknown as Promise<PiAi>;
  return piAiPromise;
}

export async function completeModel(args: {
  model: string;
  request: ChatCompletionRequest;
  apiKey: string;
  sessionId?: string;
}): Promise<Record<string, unknown>> {
  const pi = await piAi();
  const model = buildModel(pi, args.model);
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
  sessionId?: string;
}): Promise<AsyncIterable<Record<string, unknown>>> {
  const pi = await piAi();
  const model = buildModel(pi, args.model);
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
  const registered = pi.getModel?.(provider, nativeId) ?? pi.getModel?.(provider, modelId);
  return contextWindowForModel(modelId, registered);
}

// Registry-only pricing: a model missing from the registry yields null
// (unknown), never the zero-cost fallback buildModel uses for execution.
export async function modelPricingLookup(): Promise<PricingLookup> {
  const pi = await piAi();
  return (modelId: string): ModelPricing | null => {
    const provider = providerForModel(modelId);
    const nativeId = nativeModelId(modelId);
    const registered = pi.getModel?.(provider, nativeId) ?? pi.getModel?.(provider, modelId);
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

function buildModel(pi: PiAi, modelId: string): Record<string, unknown> {
  const provider = providerForModel(modelId);
  const nativeId = nativeModelId(modelId);
  const registered = pi.getModel?.(provider, nativeId) ?? pi.getModel?.(provider, modelId);
  const id = registered?.id ?? (provider === "anthropic" ? nativeId.replace(/(?<=\d)\.(?=\d)/g, "-") : nativeId);
  return {
    ...(registered ?? {}),
    id,
    name: registered?.name ?? id,
    provider,
    api: registered?.api ?? defaultApi(provider),
    baseUrl: registered?.baseUrl ?? defaultBaseUrl(provider),
    reasoning: registered?.reasoning ?? false,
    input: registered?.input ?? ["text"],
    cost: registered?.cost ?? { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
    contextWindow: contextWindowForModel(modelId, registered) ?? 128000,
    maxTokens: registered?.maxTokens ?? 16384,
  };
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
  return OPENROUTER_BASE_URL;
}
