import { HttpError } from "./errors";
import { providerForModel } from "./model";
import {
  DEFAULT_REQUIRED_REASONING,
  effectiveReasoningForModel,
  normalizeRequestedReasoning,
} from "./reasoning";
import { isRecord } from "./types";
import type { ChatCompletionRequest, ReasoningEffort, ResponseFormat } from "./types";

const DEFAULT_OPENAI_RESPONSES_REASONING: ReasoningEffort = DEFAULT_REQUIRED_REASONING;
const BASETEN_REASONING_MIN_COMPLETION_TOKENS: Partial<Record<ReasoningEffort, number>> = {
  high: 192,
  xhigh: 256,
};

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
  const requestedResponseFormat = request.response_format;
  if (requestedResponseFormat !== undefined) {
    options.responseFormat = responseFormat(requestedResponseFormat);
    // pi-ai 0.79 keeps responseFormat in options but does not serialize it in
    // simple OpenAI adapters, so patch the provider payload at the boundary.
    options.onPayload = (payload: unknown) => payloadWithResponseFormat(payload, requestedResponseFormat, model);
  }

  const explicitReasoning = normalizeRequestedReasoning(request);
  const requestedReasoning = effectiveReasoningForModel({
    request,
    selectedModel,
    supportedLevels: supportedThinkingLevels(model, pi),
  });
  validateBasetenReasoningBudget(request, selectedModel, requestedReasoning);
  if (requestedReasoning !== undefined) {
    options.reasoning = requestedReasoning;
  } else if (explicitReasoning !== "off" && needsDefaultReasoning(model)) {
    options.reasoning = DEFAULT_OPENAI_RESPONSES_REASONING;
  }
  return options;
}

function validateBasetenReasoningBudget(
  request: ChatCompletionRequest,
  selectedModel: string,
  reasoning: ReasoningEffort | undefined
): void {
  if (
    reasoning === undefined ||
    reasoning === "off" ||
    providerForModel(selectedModel) !== "baseten"
  ) {
    return;
  }
  const minimum = BASETEN_REASONING_MIN_COMPLETION_TOKENS[reasoning];
  if (minimum === undefined) return;
  const requested = request.max_completion_tokens ?? request.max_tokens;
  if (requested === undefined || requested >= minimum) return;

  const param = request.max_completion_tokens !== undefined ? "max_completion_tokens" : "max_tokens";
  throw new HttpError(
    400,
    `Baseten model ${selectedModel} with reasoning_effort '${reasoning}' requires ${param} >= ${minimum}; ` +
      "lower reasoning_effort or increase the completion token budget.",
    "invalid_request_error",
    param
  );
}

function responseFormat(format: ResponseFormat): Record<string, unknown> {
  if (format.type !== "json_schema") return format;
  return {
    type: "json_schema",
    jsonSchema: format.json_schema,
  };
}

function payloadWithResponseFormat(
  payload: unknown,
  format: ResponseFormat,
  model: Record<string, unknown>
): unknown {
  if (!isRecord(payload)) return undefined;
  const providerFormat = providerResponseFormat(format, model);
  if (providerFormat === null) return undefined;
  if (model.api === "openai-responses" || model.api === "azure-openai-responses") {
    return {
      ...payload,
      text: {
        ...(isRecord(payload.text) ? payload.text : {}),
        format: providerFormat,
      },
    };
  }
  if (model.api === "openai-completions") {
    return { ...payload, response_format: providerFormat };
  }
  return undefined;
}

function providerResponseFormat(
  format: ResponseFormat,
  model: Record<string, unknown>
): Record<string, unknown> | null {
  if (format.type === "text") return null;
  if (format.type === "json_object") return format;
  if (model.api === "openai-responses" || model.api === "azure-openai-responses") {
    return { ...format.json_schema, type: "json_schema" };
  }
  return format;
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
