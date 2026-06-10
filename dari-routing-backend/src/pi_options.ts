import { effectiveReasoningForModel, normalizeRequestedReasoning } from "./reasoning";
import type { ChatCompletionRequest, ResponseFormat } from "./types";

const DEFAULT_OPENAI_RESPONSES_REASONING = "low";

type PiOptionsSupport = {
  getSupportedThinkingLevels?: (model: Record<string, unknown>) => string[];
};

export function buildOptions(
  request: ChatCompletionRequest,
  apiKey: string,
  selectedModel: string,
  model: Record<string, unknown>,
  pi: PiOptionsSupport,
  sessionId?: string
): Record<string, unknown> {
  const options: Record<string, unknown> = {
    apiKey,
    maxRetries: 0,
    timeoutMs: 1800_000,
    metadata: {
      ...(request.metadata ?? {}),
      ...(request.user ? { user: request.user } : {}),
    },
    // Feeds OpenAI prompt_cache_key + session-affinity headers inside pi-ai;
    // ignored by providers without session-based caching.
    ...(sessionId ? { sessionId } : {}),
  };
  if (request.temperature !== undefined) options.temperature = request.temperature;
  if (request.top_p !== undefined) options.topP = request.top_p;
  if (request.max_completion_tokens !== undefined || request.max_tokens !== undefined) {
    options.maxTokens = request.max_completion_tokens ?? request.max_tokens;
  }
  if (request.stop !== undefined) options.stop = request.stop;
  if (request.tool_choice !== undefined) options.toolChoice = request.tool_choice;
  if (request.response_format !== undefined) {
    options.responseFormat = responseFormat(request.response_format);
  }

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
  const thinkingLevelMap = isRecord(model.thinkingLevelMap)
    ? model.thinkingLevelMap
    : {};
  return !("off" in thinkingLevelMap);
}

function supportedThinkingLevels(
  model: Record<string, unknown>,
  pi: PiOptionsSupport
): string[] {
  const levels = pi.getSupportedThinkingLevels?.(model);
  if (Array.isArray(levels)) {
    return levels.filter((level) => typeof level === "string");
  }
  return model.reasoning === true
    ? ["off", "minimal", "low", "medium", "high", "xhigh"]
    : ["off"];
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
