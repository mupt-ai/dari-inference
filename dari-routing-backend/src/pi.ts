import { nativeModelId, providerForModel } from "./model";
import { buildContext } from "./pi_context";
import { effectiveReasoningForModel, normalizeRequestedReasoning } from "./reasoning";
import type { ChatCompletionRequest, ResponseFormat } from "./types";

const OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1";
const OPENAI_BASE_URL = "https://api.openai.com/v1";
const ANTHROPIC_BASE_URL = "https://api.anthropic.com";
const DEFAULT_OPENAI_RESPONSES_REASONING = "low";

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

export function buildOptions(
  request: ChatCompletionRequest,
  apiKey: string,
  selectedModel: string,
  model: Record<string, unknown>,
  pi: PiAi
): Record<string, unknown> {
  const options: Record<string, unknown> = {
    apiKey,
    maxRetries: 0,
    timeoutMs: 1800_000,
    metadata: {
      ...(request.metadata ?? {}),
      ...(request.user ? { user: request.user } : {}),
    },
  };
  if (request.temperature !== undefined) options.temperature = request.temperature;
  if (request.top_p !== undefined) options.topP = request.top_p;
  if (request.max_completion_tokens !== undefined || request.max_tokens !== undefined) {
    options.maxTokens = request.max_completion_tokens ?? request.max_tokens;
  }
  if (request.stop !== undefined) options.stop = request.stop;
  if (request.tool_choice !== undefined) options.toolChoice = request.tool_choice;
  if (request.response_format !== undefined) options.responseFormat = responseFormat(request.response_format);
  const explicitReasoning = normalizeRequestedReasoning(request);
  const requestedReasoning = effectiveReasoningForModel({
    request,
    selectedModel,
    supportedLevels: supportedThinkingLevels(model, pi),
  });
  if (requestedReasoning !== undefined) {
    options.reasoning = requestedReasoning;
  } else if (explicitReasoning !== "off" && needsDefaultReasoning(model)) {
    options.reasoning = DEFAULT_OPENAI_RESPONSES_REASONING;
  }
  return options;
}

function responseFormat(format: ResponseFormat): Record<string, unknown> {
  if (format.type !== "json_schema") return format;
  return {
    type: "json_schema",
    jsonSchema: format.json_schema,
  };
}

function needsDefaultReasoning(model: Record<string, unknown>): boolean {
  if (model.api !== "openai-responses" || model.reasoning !== true) return false;
  const thinkingLevelMap = isRecord(model.thinkingLevelMap) ? model.thinkingLevelMap : {};
  return !("off" in thinkingLevelMap);
}

function supportedThinkingLevels(model: Record<string, unknown>, pi: PiAi): string[] {
  const levels = pi.getSupportedThinkingLevels?.(model);
  if (Array.isArray(levels)) return levels.filter((level) => typeof level === "string");
  return model.reasoning === true ? ["off", "minimal", "low", "medium", "high", "xhigh"] : ["off"];
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
