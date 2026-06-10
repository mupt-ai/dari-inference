import { nativeModelId, providerForModel } from "./model";
import { buildContext } from "./pi_context";
import { buildOptions } from "./pi_options";
import type { ChatCompletionRequest } from "./types";

const OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1";
const OPENAI_BASE_URL = "https://api.openai.com/v1";
const ANTHROPIC_BASE_URL = "https://api.anthropic.com";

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
}): Promise<Record<string, unknown>> {
  const pi = await piAi();
  const model = buildModel(pi, args.model);
  return await pi.completeSimple(
    model,
    buildContext(args.request),
    buildOptions(args.request, args.apiKey, args.model, model, pi)
  );
}

export async function streamModel(args: {
  model: string;
  request: ChatCompletionRequest;
  apiKey: string;
}): Promise<AsyncIterable<Record<string, unknown>>> {
  const pi = await piAi();
  const model = buildModel(pi, args.model);
  return pi.streamSimple(
    model,
    buildContext(args.request),
    buildOptions(args.request, args.apiKey, args.model, model, pi)
  );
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
    contextWindow: registered?.contextWindow ?? 128000,
    maxTokens: registered?.maxTokens ?? 16384,
  };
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
